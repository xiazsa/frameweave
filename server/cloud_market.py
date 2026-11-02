"""Vast inventory, expiring quotes and explicit, non-retrying rental submission."""
import json
import os
import secrets
import time
from pathlib import Path

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from .cloud_gpu import VastHTTPError


class Search(BaseModel):
    gpu: str = Field(default='RTX PRO 6000', max_length=64)
    country: str = Field(default='', max_length=2, pattern='^([A-Z]{2})?$')
    cpu: str = Field(default='', max_length=80)
    min_up: float = Field(default=100, ge=100, le=100000)
    min_down: float = Field(default=100, ge=100, le=100000)
    disk: int = Field(default=250, ge=250, le=1000)
    max_hourly: float = Field(default=3, gt=0, le=20)


class QuoteRequest(BaseModel):
    offer_id: int = Field(gt=0)
    filters: Search


class RentRequest(BaseModel):
    quote_id: str = Field(min_length=16, max_length=64)
    confirm_cost: bool


class SelectRequest(BaseModel):
    instance_id: int = Field(gt=0)


class Market:
    def __init__(self, service):
        self.s = service
        self.asset_dir = Path(os.environ.get('COMFYLAN_CLOUD_DEPLOY_DIR', str(service.data/'cloud-deploy')))
        with service.db() as c:
            c.executescript('''
                CREATE TABLE IF NOT EXISTS cloud_recent(instance_id INTEGER PRIMARY KEY, config TEXT, used REAL);
                CREATE TABLE IF NOT EXISTS cloud_quotes(id TEXT PRIMARY KEY, actor TEXT, expires REAL, value TEXT, state TEXT, instance_id INTEGER);
            ''')
        self.remember(service.config())

    def remember(self, cfg):
        if cfg.get('instance_id'):
            with self.s.db() as c:
                c.execute('INSERT INTO cloud_recent VALUES(?,?,?) ON CONFLICT(instance_id) DO UPDATE SET config=excluded.config,used=excluded.used',
                          (cfg['instance_id'], json.dumps(cfg), time.time()))

    def cloud_ids(self):
        with self.s.db() as c:
            return {json.loads(r['config']).get('worker_id') for r in c.execute('SELECT config FROM cloud_recent')}

    def recent(self):
        with self.s.db() as c:
            return [{'instance_id':r['instance_id'],'last_used':r['used'],
                     'current':r['instance_id']==self.s.config().get('instance_id')}
                    for r in c.execute('SELECT * FROM cloud_recent ORDER BY used DESC LIMIT 12')]

    def idle(self, reconcile=False):
        if not reconcile:
            with self.s.db() as c:
                if c.execute("SELECT 1 FROM cloud_quotes WHERE state='submitted' AND instance_id IS NULL").fetchone():
                    raise RuntimeError('此前租用结果未确认，请先核对租用结果，防止重复计费')
        if self.s.state()['phase']!='idle':
            raise RuntimeError('请等待当前云实例操作完成')
        self.s.refresh(True)
        if self.s.error:raise RuntimeError(self.s.error)
        if self.s.config().get('instance_id') and self.s.cache.get('raw',{}).get('actual_status') not in ('exited','stopped'):
            raise RuntimeError('请先等待当前云 GPU 完成任务并停机，再切换机器')
        with self.s.db() as c:
            if c.execute("SELECT 1 FROM jobs WHERE worker_id=? AND status IN ('assigned','running','collecting','uncertain')",(self.s.config().get('worker_id'),)).fetchone():
                raise RuntimeError('当前云节点仍有未完成或待核对的任务')

    def switch(self, cfg):
        self.s.close_tunnel()
        self.s.enable(False)
        self.s.save_config(cfg)
        self.s.cache={};self.s.last_attempt=0
        self.remember(cfg)

    def select(self, iid, actor):
        with self.s.lock:
            if iid==self.s.config().get('instance_id'):return
            self.idle()
            with self.s.db() as c:
                row=c.execute('SELECT config FROM cloud_recent WHERE instance_id=?',(iid,)).fetchone()
            if not row:raise RuntimeError('该实例不在平台已配置的最近使用记录中')
            cfg=json.loads(row['config'])
            if not cfg.get('worker_id'):raise RuntimeError('该实例尚未完成部署')
            self.switch(cfg);self.s.refresh(True)
            self.s.audit(actor,'select',f'切换到历史实例 {iid}，尚未启动')

    def activate(self, iid):
        cfg={**self.s.config(),'instance_id':iid,'worker_id':'','new_deployment':True}
        self.switch(cfg)
        self.s.save({'phase':'deploying','jobs':[],'since':time.time(),'message':'新实例已创建，正在准备连接与模型；尚未接单'})

    def reconcile(self, actor):
        with self.s.lock:
            with self.s.db() as c:
                pending=c.execute("SELECT * FROM cloud_quotes WHERE state='submitted' AND instance_id IS NULL ORDER BY expires LIMIT 1").fetchone()
            if not pending:return {'message':'没有待核对的租用请求'}
            self.idle(reconcile=True)
            rows=self.s.list_instances()
            if not isinstance(rows,list):raise RuntimeError('实例列表暂不可用，请到 Vast 核对')
            matches=[r for r in rows if r.get('label')=='FrameWeave-'+pending['id'][:12]]
            if len(matches)!=1:raise RuntimeError('尚未查到唯一匹配实例，请稍后核对；不会重复购买')
            iid=int(matches[0]['id'])
            with self.s.db() as c:c.execute("UPDATE cloud_quotes SET state='created',instance_id=? WHERE id=?",(iid,pending['id']))
            self.activate(iid)
            self.s.audit(actor,'reconcile',f'核对并接管实例 {iid}，未重新购买')
            return {'message':f'已确认实例 {iid}，继续部署'}

    def visible_workers(self, rows):
        ids=self.cloud_ids()
        cfg=self.s.config()
        running=self.s.cache.get('raw',{}).get('actual_status')=='running'
        fresh=time.time()-self.s.cache.get('at',0)<90
        result=[]
        for w in rows:
            if w['info'].get('retired'):continue
            w['cloud']=w['id'] in ids
            if w['cloud'] and not (w['id']==cfg.get('worker_id') and running and fresh and w['online'] and w['info'].get('ready')):continue
            result.append(w)
        return result

    def search(self, f, offer_id=None):
        q={'verified':{'eq':True},'rentable':{'eq':True},'rented':{'eq':False},
           'num_gpus':{'eq':1},'gpu_ram':{'gte':80000},'cuda_max_good':{'gte':13},
           'direct_port_count':{'gte':1},'cpu_arch':{'eq':'amd64'},'cpu_ram':{'gte':64000},'cpu_cores_effective':{'gte':8},
           'reliability2':{'gte':0.98},'disk_space':{'gte':f.disk},
           'inet_up':{'gte':f.min_up},'inet_down':{'gte':f.min_down},
           'dph_total':{'lte':f.max_hourly},'allocated_storage':f.disk,
           'type':'on-demand','limit':200,'order':[['dph_total','asc']]}
        if f.country:q['geolocation']={'in':[f.country]}
        if offer_id:q['ask_contract_id']={'eq':offer_id}
        rows=self.s.request('POST','bundles/',q).get('offers',[])
        if not isinstance(rows,list):raise RuntimeError('库存数据格式异常')
        offers=[]
        for r in rows:
            if f.gpu.casefold() not in str(r.get('gpu_name','')).casefold():continue
            if f.cpu.casefold() not in str(r.get('cpu_name','')).casefold():continue
            if offer_id and r.get('id')!=offer_id:continue
            price=self.s.number(r.get('dph_total'))
            if price is None or price<=0 or price>f.max_hourly:continue
            item={k:r.get(k) for k in ('id','machine_id','gpu_name','gpu_ram','cpu_name','cpu_cores_effective','cpu_ram','geolocation','inet_up','inet_down','inet_up_cost','inet_down_cost','reliability2','disk_bw','cuda_max_good','dph_total','storage_cost')}
            item['disk']=f.disk
            # Provider rates are USD/GB/month and USD/GB; never treat them as USD/TB.
            item['storage_hourly']=(self.s.number(r.get('storage_cost')) or 0)*f.disk/720
            item['model_download_gb']=150.739
            rate=self.s.number(r.get('inet_down_cost'))
            item['model_ingress_cost']=None if rate is None else rate*150.739
            item['download_floor_minutes']=150.739*8000/float(r['inet_down'])/60 if r.get('inet_down') else None
            offers.append(item)
        offers.sort(key=lambda r:(r['dph_total'],-(r.get('reliability2') or 0),-min(r.get('inet_up') or 0,r.get('inet_down') or 0)))
        return {'offers':offers[:30],'at':time.time(),'sample_limit':200}

    def quote(self, body, actor):
        rows=self.search(body.filters,body.offer_id)['offers']
        if not rows:raise RuntimeError('该机器已不可租或不再符合筛选条件，请刷新库存')
        qid=secrets.token_urlsafe(24);expires=time.time()+120
        value={'offer':rows[0],'filters':body.filters.model_dump()}
        with self.s.db() as c:
            c.execute('INSERT INTO cloud_quotes VALUES(?,?,?,?,?,NULL)',(qid,actor,expires,json.dumps(value),'quoted'))
        return {'quote_id':qid,'expires':expires,**value,'existing_storage_hourly':self.s.snapshot().get('storage_hourly')}

    def rent(self, body, actor):
        if not body.confirm_cost:raise RuntimeError('请先确认费用与新机部署方式')
        with self.s.lock:
            with self.s.db() as c:
                row=c.execute('SELECT * FROM cloud_quotes WHERE id=? AND actor=?',(body.quote_id,actor)).fetchone()
            if not row:raise RuntimeError('报价不存在')
            if row['state']!='quoted':
                if row['instance_id']:
                    with self.s.db() as c:known=c.execute('SELECT 1 FROM cloud_recent WHERE instance_id=?',(row['instance_id'],)).fetchone()
                    if not known:
                        self.idle();self.activate(row['instance_id'])
                    return {'instance_id':row['instance_id'],'submitted':True}
                raise RuntimeError('该请求已提交或结果待核对，禁止重复购买；请查看官方实例列表')
            if row['expires']<time.time():raise RuntimeError('报价已过期，请重新选择')
            self.idle()
            cfg=self.s.config()
            from .cloud_preflight import validate_local
            validate_local(self.s,self.asset_dir)
            value=json.loads(row['value']);old=value['offer'];f=Search(**value['filters'])
            rows=self.search(f,old['id'])['offers']
            if not rows:raise RuntimeError('该机器已被占用，请刷新库存')
            fresh=rows[0]
            if any(fresh.get(k)!=old.get(k) for k in ('machine_id','dph_total','storage_cost','inet_up_cost','inet_down_cost')):
                raise RuntimeError('报价已变化，请重新确认费用')
            ingress=fresh.get('model_ingress_cost')
            if ingress is None:raise RuntimeError('无法核实模型下载流量费，已阻止租用')
            if (self.s.cache.get('balance') or 0)<fresh['dph_total']+ingress:
                raise RuntimeError('余额不足一小时运行费与模型下载流量费，请先充值或选择流量费更低的机器')
            # Persist BEFORE the request: an ambiguous provider timeout must never cause a second purchase.
            with self.s.db() as c:c.execute("UPDATE cloud_quotes SET state='submitted' WHERE id=?",(body.quote_id,))
            self.s.audit(actor,'rent',f"管理员确认租用报价 {fresh['id']}，每小时 ${fresh['dph_total']:.4f}")
            try:
                result=self.s.request('PUT',f"asks/{fresh['id']}/",{
                    'client_id':'me','image':'pytorch/pytorch:2.11.0-cuda13.0-cudnn9-runtime',
                    'disk':f.disk,'label':'FrameWeave-'+body.quote_id[:12],
                    'runtype':'ssh_direct','env':{},'cancel_unavail':True,
                    'onstart':'chown root:root /root /root/.ssh /root/.ssh/authorized_keys && chmod go-w /root && chmod 700 /root/.ssh && chmod 600 /root/.ssh/authorized_keys; mkdir -p /workspace/logs; if [ -f /workspace/cloud-prep/ready.flag ]; then /workspace/env/bin/python /workspace/cloud-prep/supervise_cloud.py --daemon; elif [ -f /workspace/cloud-prep/launched.flag ]; then rm -f /workspace/cloud-prep/failed.flag; nohup bash /workspace/cloud-prep/deploy.sh >> /workspace/logs/deploy.log 2>&1 < /dev/null & fi'})
                iid=int(result['new_contract'])
            except Exception as e:
                if isinstance(e,VastHTTPError) and e.status in (400,401,403,404,409,422):
                    with self.s.db() as c:c.execute("UPDATE cloud_quotes SET state='rejected' WHERE id=?",(body.quote_id,))
                    self.s.audit(actor,'rent-rejected',f'Vast 拒绝租用，HTTP {e.status}: {e}')
                    raise RuntimeError('Vast 未接受租用，请刷新库存或检查密钥权限后重新选择') from None
                self.s.audit(actor,'rent-uncertain','租用结果需要到 Vast 实例列表核对；不会自动重试购买')
                raise RuntimeError('租用响应未确认，禁止重复购买；请到 Vast 实例列表核对 FrameWeave 标签') from None
            with self.s.db() as c:c.execute("UPDATE cloud_quotes SET state='created',instance_id=? WHERE id=?",(iid,body.quote_id))
            self.activate(iid)
            return {'instance_id':iid,'submitted':True}


def install_market(router, service, admin):
    market=Market(service);service.market=market
    def run(fn,*args):
        try:return fn(*args)
        except RuntimeError as e:raise HTTPException(409,str(e)) from None
    @router.get('/recent')
    def recent():return {'items':market.recent()}
    @router.post('/reconcile')
    def reconcile(u=Depends(admin)):return run(market.reconcile,u['name'])
    @router.post('/offers')
    def offers(body:Search):return run(market.search,body)
    @router.post('/quote')
    def quote(body:QuoteRequest,u=Depends(admin)):return run(market.quote,body,u['name'])
    @router.post('/rent')
    def rent(body:RentRequest,u=Depends(admin)):return run(market.rent,body,u['name'])
    @router.post('/select')
    def select(body:SelectRequest,u=Depends(admin)):
        run(market.select,body.instance_id,u['name']);return {'ok':True}
    return market
