/** Read the full response before telling the server it may clear this session.
 * Keep a browser-side copy if the native download UI is dismissed. */
export async function downloadPrivate(url:string, name:string) {
  const response=await fetch(url,{cache:'no-store',credentials:'same-origin',headers:{'X-Private-Download':'1'}});
  if(!response.ok)throw new Error('结果尚未完整下载，临时文件仍保留');
  const receipt=response.headers.get('X-Private-Receipt');
  const media=response.headers.get('X-Private-Media');
  if(!receipt||!media)throw new Error('无痕下载回执缺失');
  const data=await response.blob();
  const expected=response.headers.get('content-length');
  if(!data.size || (expected!==null && !response.headers.has('content-encoding') && Number(expected)!==data.size))
    throw new Error('结果不完整，临时文件仍保留');
  const objectUrl=URL.createObjectURL(data);
  const anchor=document.createElement('a');
  anchor.href=objectUrl;
  anchor.download=name||'result';
  anchor.click();
  return {objectUrl, name:anchor.download,receipt,media};
}
