"use client";
import {forwardRef,useState} from "react";
import {Button} from "@/components/ui/button";
interface Props {id:string;name:string;enabled:boolean;admin:boolean;onChanged:()=>void}
export const CanvasAccessControl=forwardRef<HTMLButtonElement,Props>(function CanvasAccessControl({id,name,enabled,admin,onChanged},ref){
 const [busy,setBusy]=useState(false);const [error,setError]=useState("");
 async function handleToggle(){setBusy(true);setError("");try{
  const response=await fetch(`/api/lan/admin/users/${encodeURIComponent(id)}/canvas-access`,{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({enabled:!enabled})});
  const result=await response.json();if(!response.ok)throw new Error(result.detail||"权限保存失败");onChanged();
 }catch(reason){setError(reason instanceof Error?reason.message:"权限保存失败");}finally{setBusy(false);}}
 return <span className="flex flex-col gap-1"><Button ref={ref} type="button" size="sm" variant="outline" role="switch" aria-label={`${name}的无限画布权限`} aria-checked={admin||enabled} disabled={admin||busy} onClick={handleToggle}>{busy?"保存中…":admin?"画布：管理员":enabled?"画布：已开放":"画布：未开放"}</Button>{error&&<span role="alert" className="text-xs text-destructive">{error}</span>}</span>;
});
CanvasAccessControl.displayName="CanvasAccessControl";
