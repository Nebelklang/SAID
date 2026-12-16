// Isolated from the editor. Only public, credential-free HTTPS GETs.
self.onmessage=async({data})=>{
  const searching=typeof data.query==="string";
  const limit=searching?128*1024:96*1024**2;
  try{
    const url=new URL(searching?"https://api.dailymotion.com/videos":data.url);
    if(url.protocol!=="https:"||url.username||url.password||url.port||url.hash)throw Error();
    if(searching){
      url.search=new URLSearchParams({fields:"id,title,duration",limit:"8",
        search:data.query.slice(0,240)});
    }
    const options={credentials:"omit",redirect:"error",cache:"no-store",
      referrerPolicy:"no-referrer",signal:AbortSignal.timeout(searching?12000:900000)};
    let height=null;
    if(!searching&&url.pathname.endsWith(".json")){
      const manifest=await fetch(url,options);
      if(!manifest.ok||!manifest.headers.get("content-type")?.startsWith("application/json"))throw Error();
      const reader=manifest.body.getReader(),pieces=[];
      let length=0;
      for(;;){
        const {done,value}=await reader.read();
        if(done)break;
        length+=value.length;
        if(length>65536){await reader.cancel();throw Error();}
        pieces.push(value);
      }
      const catalogue=JSON.parse(await new Blob(pieces).text());
      if(catalogue.schema!=="said.preview.v1"||!Array.isArray(catalogue.variants))throw Error();
      const best=catalogue.variants.filter(v=>Number.isSafeInteger(v.height)&&v.height>0&&v.height<=480&&
        Number.isSafeInteger(v.bytes)&&v.bytes>0&&v.bytes<=limit&&typeof v.url==="string")
        .sort((a,b)=>b.height-a.height||a.bytes-b.bytes)[0];
      if(!best)throw Error();
      const media=new URL(best.url,url);
      if(media.origin!==url.origin||media.username||media.password||media.hash)throw Error();
      url.href=media.href;height=best.height;
    }
    const response=await fetch(url,options);
    const type=response.headers.get("content-type")?.split(";")[0];
    const total=Number(response.headers.get("content-length"));
    if(response.status!==200||total>limit||(!searching&&!["video/mp4","video/webm"].includes(type)))throw Error();
    let size=0,last=0;
    const chunks=[],reader=response.body.getReader();
    for(;;){
      const {done,value}=await reader.read();
      if(done)break;
      size+=value.length;
      if(size>limit){await reader.cancel();throw Error();}
      chunks.push(value);
      if(!searching&&performance.now()-last>250){
        last=performance.now();postMessage({size,total});
      }
    }
    const blob=new Blob(chunks,{type});
    if(searching){
      const {list}=JSON.parse(await blob.text());
      postMessage({hits:list.slice(0,8).filter(v=>/^[a-z0-9]+$/i.test(v.id)&&typeof v.title==="string")
        .map(v=>({id:v.id,title:v.title.slice(0,180),duration:Number(v.duration)||null}))});
    }else postMessage({blob,height});
  }catch{postMessage({error:true});}
  self.close();
};
