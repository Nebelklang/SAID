// Sample a private, paused decoder, never seek the user's preview or transmit pixels.
// Require a compact approach, a stationary contact surface and a sudden stop.
// Deliberately abstain on cuts, pans, continuing motion and ambiguous geometry.
const W=160,H=96,step=50;

function change(a,b){
  let x=W,y=H,r=-1,d=-1,count=0;
  for(let j=0;j<H;j++) for(let i=0;i<W;i++){
    const p=j*W+i;
    if(Math.abs(a[p]-b[p])<32) continue;
    count++;
    x=Math.min(x,i);r=Math.max(r,i);y=Math.min(y,j);d=Math.max(d,j);
  }
  return {x,y,r,d,count,w:r-x+1,h:d-y+1};
}

function surface(a,b,axis,position,lo,hi){
  const vertical=axis==="x";
  for(let v=position-1;v<=position+1;v++){
    if(v<2 || v>=(vertical?W:H)-2) continue;
    let hits=0;
    for(let i=lo;i<hi;i++){
      const p=vertical?i*W+v:v*W+i,offset=vertical?1:W;
      const before=a[p+offset]-a[p-offset],after=b[p+offset]-b[p-offset];
      // The arriving door can invert contrast against the fixed jamb.
      if(Math.abs(before)>30 && Math.abs(after)>30 && (vertical || before*after>0)) hits++;
    }
    if(hits>=(hi-lo)*.72) return true;
  }
  return false;
}

function contact(frames){
  const [a,b,c,d,e]=frames;
  const first=change(a,b),last=change(b,c);
  if(first.count<18 || last.count<18 || Math.max(first.count,last.count)>W*H*.15 ||
     change(c,d).count>last.count*.12 || change(c,e).count>last.count*.18) return;
  if(last.h>H*.46 && first.h>H*.46 && last.w<=24 && first.w<=24 &&
     Math.abs(last.y-first.y)<4 && Math.abs(last.d-first.d)<4){
    for(const dir of [-1,1]){
      const edge=dir===1?last.r:last.x;
      const advance=dir*(edge-(dir===1?first.r:first.x));
      if(advance>=2 && advance<=18 && edge>12 && edge<W-12 &&
         surface(a,c,"x",edge+dir,last.y+3,last.d-3)) return "door-close";
    }
  }
  const down=last.d-first.d;
  if(last.w<5 || last.w>38 || last.h>64 || first.h>64 || down<3 || down>19 ||
     Math.abs(first.x+first.r-last.x-last.r)>12 || last.d<42 || last.d>91) return;
  const line=last.d+1;
  if(last.x<15 || last.r>W-16 ||
     !surface(a,c,"y",line,last.x-15,last.x-1) ||
     !surface(a,c,"y",line,last.r+2,last.r+16)) return;
  // A wider contact than the elevated wrist, or a projecting shoe below a shin.
  const widthAt=y=>{
    let n=0;
    for(let x=last.x;x<=last.r;x++){
      const p=y*W+x;
      if(Math.abs(a[p]-c[p])>=32) n++;
    }
    return n;
  };
  if(widthAt(last.d-1)<last.w*.5) return;
  if(line<=73 && last.h>=last.w*.55 && last.h<=last.w*2.7){
    // Require a narrower connected wrist above the contact. Reject a loose block.
    const back=last.d-Math.round(last.w*.85);
    if(back<8) return;
    for(let i=last.x+1;i<last.r-2;i++){
      if(!surface(c,c,"x",i,back-7,back)) continue;
      for(let j=i+3;j<last.r;j++){
        if(j-i<last.w*.8 && surface(c,c,"x",j,back-7,back)) return "table-hit";
      }
    }
  }
  if(line>=78 && last.w>=10 && last.h>=last.w &&
     surface(c,c,"x",last.x,last.d-21,last.d-7)) return "footstep";
}

function seek(video,time){
  return new Promise((resolve,reject)=>{
    const done=ok=>{
      clearTimeout(timer);
      video.onseeked=video.onerror=null;
      if(ok) resolve(); else reject(Error("visual"));
    };
    const timer=setTimeout(()=>done(false),2500);
    video.onseeked=()=>done(video.readyState>=2);
    video.onerror=()=>done(false);
    video.currentTime=time;
  });
}

export async function videoCues(video,current,baked){
  if(video.duration>60 || !video.videoWidth || !video.videoHeight) throw Error("visual");
  const ctx=document.createElement("canvas");
  ctx.width=W;ctx.height=H;
  const paint=ctx.getContext("2d",{willReadFrequently:true});
  const frames=[],events=[],deadline=performance.now()+45000;
  video.muted=true;
  try {
    for(let ms=0;ms<video.duration*1000-5;ms+=step){
      if(!current() || performance.now()>deadline) throw Error("visual");
      await seek(video,(ms+1)/1000);
      if(!ms && !baked){
        // A video with embedded sound is not a new, silent source.
        if(!video.captureStream) throw Error("visual");
        const stream=video.captureStream();
        const silent=stream.getVideoTracks().length===1 && !stream.getAudioTracks().length;
        for(const track of stream.getTracks()) track.stop();
        if(!silent) throw Error("context");
      }
      paint.drawImage(video,0,0,W,H);
      const rgba=paint.getImageData(0,0,W,H).data,gray=new Uint8Array(W*H);
      for(let i=0;i<gray.length;i++) gray[i]=(rgba[4*i]+2*rgba[4*i+1]+rgba[4*i+2])/4;
      frames.push(gray);
      if(frames.length<5) continue;
      const effect=contact(frames);
      if(effect) events.push({ms:ms-2*step,effect});
      frames.shift();
    }
    return events;
  } finally {
    video.removeAttribute("src");
    video.load();
  }
}
