import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {el, button} from "./dom.js";

export function outline(ctx,r){
  ctx.beginPath();
  if(r.shape==="polygon"){
    for(const [x,y] of r.polygon)ctx.lineTo(r.x+x*r.w/1000,r.y+y*r.h/1000);
    ctx.closePath();
  }else if(r.shape==="ellipse"){
    ctx.ellipse(r.x+r.w/2,r.y+r.h/2,Math.abs(r.w)/2,Math.abs(r.h)/2,0,0,2*Math.PI);
  }else ctx.rect(r.x,r.y,r.w,r.h);
  ctx.stroke();
}

const clamp=(v,min,max)=>Math.max(min,Math.min(v,max));


function transform(box,mode,dx,dy,image){
  const {x,y,w,h}=box;
  if(mode==="move")return {x:clamp(x+dx,0,image.width-w),y:clamp(y+dy,0,image.height-h),w,h};
  const left=mode.endsWith("w")?clamp(x+dx,0,x+w-4):x;
  const top=mode.startsWith("n")?clamp(y+dy,0,y+h-4):y;
  const right=mode.endsWith("e")?clamp(x+w+dx,x+4,image.width):x+w;
  const bottom=mode.startsWith("s")?clamp(y+h+dy,y+4,image.height):y+h;
  return {x:left,y:top,w:right-left,h:bottom-top};
}

export function colorDialog(root,image,row,inspect,apply,tr,pointTitle=null){
  const copy=(de,en)=>()=>tr(de,en);
  const scale=Math.min(860/row.w,380/row.h,24);
  const view=el("canvas",{width:Math.max(1,Math.round(row.w*scale)),height:Math.max(1,Math.round(row.h*scale)),tabIndex:0,"aria-label":copy(saidGermanCopy["print-region.pick_a_color_from_the_original"],"Pick a color from the original")});
  const zoom=el("canvas",{width:165,height:165,"aria-label":copy(saidGermanCopy["print-region.pixel_magnifier"],"Pixel magnifier")});
  const kind=el("select",{"aria-label":copy(saidGermanCopy["print-region.apply_color_to"],"Apply color to")},
    Object.entries({paper:copy(saidGermanCopy["print-region.fill"],"Fill"),ink:copy(saidGermanCopy["print-region.ink"],"Ink"),outline:copy(saidGermanCopy["print-region.outline"],"Outline"),edge:copy(saidGermanCopy["print-region.depth"],"Depth")}).map(([value,label])=>el("option",{value},label)));
  const samples=el("div"),status=el("p",{role:"status"}),notice=el("p");
  const dialog=el("dialog",{className:"print-pipette","aria-label":pointTitle||copy(saidGermanCopy["print-region.pick_color"],"Pick color")},
    el("h3",{},pointTitle||copy(saidGermanCopy["print-region.pick_color"],"Pick color")),
    el("p",{},copy(saidGermanCopy["print-region.tap_the_original_or_use_the_arrow_keys_the_magnifier"],"Tap the original or use the arrow keys. The magnifier frames the selected pixel.")),
    view,el("div",{className:"print-bar"},zoom,el("div",{},pointTitle?null:kind,status)),notice,samples,
    button(copy(saidGermanCopy["print-region.cancel"],"Cancel"),()=>dialog.close()));
  let u=Math.floor(row.w/2),v=Math.floor(row.h/2),ticket=0,timer;
  function showWarning(){
    notice.textContent=kind.value==="paper"&&row.strokes?tr(saidGermanCopy["print-region.changing_the_fill_color_clears_the_stroke_selection_"],"Changing the fill color clears the stroke selection."):"";
    notice.hidden=!notice.textContent;
  }
  kind.onchange=showWarning;
  function paint(){
    const ctx=view.getContext("2d");
    ctx.imageSmoothingEnabled=false;
    ctx.clearRect(0,0,view.width,view.height);
    ctx.drawImage(image,row.x,row.y,row.w,row.h,0,0,view.width,view.height);
    const x=(u+0.5)*view.width/row.w,y=(v+0.5)*view.height/row.h;
    const lens=zoom.getContext("2d");
    lens.imageSmoothingEnabled=false;
    lens.clearRect(0,0,165,165);
    lens.drawImage(image,row.x+u-7,row.y+v-7,15,15,0,0,165,165);
    for(const [color,width] of [["#151515",4],["#ffac34",2]]){
      ctx.strokeStyle=lens.strokeStyle=color;
      ctx.lineWidth=lens.lineWidth=width;
      ctx.beginPath();ctx.arc(x,y,10,0,Math.PI*2);ctx.stroke();
      lens.strokeRect(77,77,11,11);
    }
    const current=++ticket;
    if(!pointTitle)samples.replaceChildren();
    status.textContent="X "+(row.x+u)+" · Y "+(row.y+v);
    clearTimeout(timer);
    if(pointTitle){
      if(!samples.childElementCount)samples.append(button(tr(saidGermanCopy["print-region.use_point"],"Use point"),()=>{dialog.close();apply([u,v]);}));
      return;
    }
    timer=setTimeout(async()=>{
      try{
        const answer=await inspect([u,v]);
        if(current!==ticket||!dialog.open)return;
        if(!answer.samples.length)status.textContent+=tr(saidGermanCopy["print-region._no_opaque_pixels"]," · No opaque pixels");
        for(const entry of answer.samples){
          const chip=el("canvas",{width:36,height:36,"aria-hidden":"true"});
          const pen=chip.getContext("2d");
          pen.fillStyle=entry.color;pen.fillRect(0,0,36,36);
          const title=entry.side===1?tr(saidGermanCopy["print-region.pixel"],"pixel"):"Median "+entry.side+" × "+entry.side;
          const choose=button(tr(title+saidGermanCopy["print-region.label"],"Use "+title),()=>{
            if(current!==ticket||!dialog.open)return;
            dialog.close();apply(kind.value,entry.color);
          });
          samples.append(el("div",{className:"print-bar"},chip,el("code",{},entry.color),choose,
            entry.side>1?entry.count+tr(entry.count===1?saidGermanCopy["print-region._opaque_pixel"]:saidGermanCopy["print-region._opaque_pixels"],entry.count===1?" opaque pixel":" opaque pixels")+(entry.mixed?tr(saidGermanCopy["print-region._mixed_colors"]," · mixed colors"):""):""));
        }
      }catch(error){if(current===ticket&&dialog.open)status.textContent=tr(error.message,error.body?.error_en||error.message);}
    },100);
  }
  view.onclick=e=>{
    const rect=view.getBoundingClientRect();
    u=clamp(Math.floor((e.clientX-rect.left)*row.w/rect.width),0,row.w-1);
    v=clamp(Math.floor((e.clientY-rect.top)*row.h/rect.height),0,row.h-1);
    paint();
  };
  view.onkeydown=e=>{
    const key={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[e.key];
    if(!key)return;
    e.preventDefault();u=clamp(u+key[0],0,row.w-1);v=clamp(v+key[1],0,row.h-1);paint();
  };
  dialog.onclose=()=>{ticket++;clearTimeout(timer);dialog.remove();};
  root.append(dialog);
  dialog.showModal();
  if(!pointTitle)showWarning();paint();
}

export function lineDialog(root,image,row,inspect,apply,tr){
  const lines=(row.repair_lines||[]).slice();
  const note=el("p",{role:"status"});
  const scale=Math.max(1,Math.min(6,Math.floor(800/row.w),Math.floor(450/row.h)));
  const view=el("canvas",{width:row.w*scale,height:row.h*scale,"aria-label":tr(saidGermanCopy["print-region.repair_with_lines"],"Repair with lines")});
  const width=el("input",{type:"number",min:1,max:8,value:2,"aria-label":tr(saidGermanCopy["print-region.line_width_in_pixels"],"Line width in pixels")});
  let a=null,b=null,busy=false;
  const pick=(which)=>colorDialog(root,image,row,null,point=>{
    if(which===0)a=point;else b=point;
    update();
  },tr,which===0?tr(saidGermanCopy["print-region.pick_start_point"],"Pick start point"):tr(saidGermanCopy["print-region.pick_end_point"],"Pick end point"));
  const first=button(tr(saidGermanCopy["print-region.pick_start"],"Pick start"),()=>pick(0)),last=button(tr(saidGermanCopy["print-region.pick_end"],"Pick end"),()=>pick(1));
  const add=button(tr(saidGermanCopy["print-region.check_line"],"Check line"),async()=>{
    const line=[...a,...b,Number(width.value)];
    if(await show([...lines,line])){
      lines.push(line);a=b=null;update();
    }
  });
  const suggest=button(tr(saidGermanCopy["print-region.detect_panel_border"],"Detect panel border"),()=>show([],true));
  const undo=button(tr(saidGermanCopy["print-region.undo_last_line"],"Undo last line"),async()=>{
    if(await show(lines.slice(0,-1))){lines.pop();update();}
  });
  const accept=button(tr(saidGermanCopy["print-region.apply_lines"],"Apply lines"),()=>{dialog.close();apply(lines);});
  const cancel=button(tr(saidGermanCopy["print-region.cancel"],"Cancel"),()=>dialog.close());
  const bar=(...items)=>el("div",{className:"print-bar"},items);
  const dialog=el("dialog",{className:"print-pipette","aria-label":tr(saidGermanCopy["print-region.reconnect_lines"],"Reconnect lines")},
    el("h3",{},tr(saidGermanCopy["print-region.reconnect_lines"],"Reconnect lines")),
    el("p",{},tr(saidGermanCopy["print-region.choose_two_points_of_the_same_color_in_the_original_"],"Choose two points of the same color in the original. SAID joins them inside the repair mask. This preview hides the new lettering.")),
    el("p",{},tr(saidGermanCopy["print-region.with_no_lines_selected_detect_horizontal_or_vertical"],"With no lines selected, detect horizontal or vertical single-color borders. Check for gaps before applying.")),
    bar(suggest,first,last,el("label",{},tr(saidGermanCopy["print-region.width_in_pixels"],"Width in pixels"),width),add),view,note,bar(undo,accept,cancel));
  function update(){
    first.textContent=a?tr(saidGermanCopy["print-region.change_start_"],"Change start · ")+a.join(", "):tr(saidGermanCopy["print-region.pick_start"],"Pick start");
    last.textContent=b?tr(saidGermanCopy["print-region.change_end_"],"Change end · ")+b.join(", "):tr(saidGermanCopy["print-region.pick_end"],"Pick end");
    add.disabled=busy||!a||!b||!width.value||!width.checkValidity()||lines.length>=8;
    suggest.disabled=busy||!!lines.length||!!a||!!b;
    undo.disabled=busy||!lines.length;
    accept.disabled=busy||!!a||!!b;
    first.disabled=last.disabled=width.disabled=busy||lines.length>=8;
    if(!busy)note.textContent=lines.length+tr(saidGermanCopy["print-region._of_8_lines_"]," of 8 lines · ")+(a&&b?tr(saidGermanCopy["print-region.check_line_"],"Check line."):a?tr(saidGermanCopy["print-region.pick_end_"],"Pick end."):b?tr(saidGermanCopy["print-region.pick_start_"],"Pick start."):tr(saidGermanCopy["print-region.check_repair_"],"Check repair."));
  }
  async function show(next,auto=false){
    busy=true;update();note.textContent=tr(saidGermanCopy["print-region.preparing_repair_"],"Preparing repair …");
    try{
      const {blob,report}=await inspect(next,auto);
      if(!dialog.open)return false;
      const bmp=await createImageBitmap(blob);
      const ctx=view.getContext("2d");
      ctx.imageSmoothingEnabled=false;
      ctx.clearRect(0,0,view.width,view.height);
      ctx.drawImage(bmp,0,0,view.width,view.height);bmp.close();
      if(auto)lines.push(...report.lines);
      busy=false;update();
      if(auto)note.textContent=lines.length?lines.length+(lines.length===1?tr(saidGermanCopy["print-region._proposed_line_check_gaps_and_edges_"]," proposed line. Check gaps and edges."):tr(saidGermanCopy["print-region._proposed_lines_check_gaps_and_edges_"]," proposed lines. Check gaps and edges.")):tr(saidGermanCopy["print-region.no_clear_border_choose_start_and_end_manually_"],"No clear border. Choose start and end manually.");
      return true;
    }catch(error){
      busy=false;update();note.textContent=tr(error.message,error.body?.error_en||error.message);
      if(!a&&!b)accept.disabled=true;
      return false;
    }
  }
  width.oninput=update;
  dialog.onclose=()=>dialog.remove();
  root.append(dialog);dialog.showModal();show(lines);
}

export function adjustRegion(root,image,rows,row,inspect,accept,tr){
  const copy=(de,en)=>()=>tr(de,en);
  const original={x:row.x,y:row.y,w:row.w,h:row.h};
  const corners={nw:copy(saidGermanCopy["print-region.top_left"],"Top left"),ne:copy(saidGermanCopy["print-region.top_right"],"Top right"),sw:copy(saidGermanCopy["print-region.bottom_left"],"Bottom left"),se:copy(saidGermanCopy["print-region.bottom_right"],"Bottom right")};
  let box=original,drag=null,scale,ox,oy;
  const canvas=el("canvas",{"aria-label":copy(saidGermanCopy["print-region.region_in_crop"],"Region in crop"),tabIndex:0});
  const ctx=canvas.getContext("2d");
  const mode=el("select",{"aria-label":copy(saidGermanCopy["print-region.crop_tool"],"Crop tool")},
    Object.entries({move:copy(saidGermanCopy["print-region.move"],"Move"),...corners}).map(([value,label])=>el("option",{value},label)));
  const info=el("output");
  const warning=el("p",{role:"alert"});
  let resetFor=null,lastBox=null;
  const save=button(copy(saidGermanCopy["print-region.apply_bounds"],"Apply bounds"),async()=>{
    if(drag||save.disabled||dialog.inert)return;
    dialog.inert=true;
    try{
      const {conflict,strokes}=await inspect(box);
      if(conflict!==null){
        warning.textContent=tr(saidGermanCopy["print-region.label_2"]+(conflict+1)+saidGermanCopy["print-region.label_3"],"Mask overlaps region "+(conflict+1)+". Adjust the frame.");
        return;
      }
      if(row.strokes&&!strokes&&resetFor!==box){
        resetFor=box;
        warning.textContent=tr(saidGermanCopy["print-region.the_selected_strokes_no_longer_fit_adjust_the_frame_"],"The selected strokes no longer fit. Adjust the frame or apply without them.");
        save.textContent=tr(saidGermanCopy["print-region.apply_without_selected_strokes"],"Apply without selected strokes");
        return;
      }
      dialog.close();
      accept(box,strokes);
    }catch(error){warning.textContent=tr(error.message,error.body?.error_en||error.message);}
    finally{dialog.inert=false;}
  });
  const bar=(...items)=>el("div",{className:"print-bar"},items);
  const step=(dx,dy)=>{
    if(drag)return;
    box=transform(box,mode.value,dx,dy,image);
    draw(true);
  };
  const inset=button(copy(saidGermanCopy["print-region.exclude_panel_borders"],"Exclude panel borders"),async()=>{
    if(drag||dialog.inert)return;
    if(box.w*box.h>1000000){warning.textContent=tr(saidGermanCopy["print-region.choose_a_crop_of_up_to_one_million_pixels_"],"Choose a crop of up to one million pixels.");return;}
    dialog.inert=true;
    try{
      const answer=await inspect(box,true);
      if(!answer.box){warning.textContent=tr(saidGermanCopy["print-region.no_clear_border_found_check_the_fill_color_or_adjust"],"No clear border found. Check the fill color or adjust manually.");return;}
      box=answer.box;
      draw(true);
      warning.textContent=tr(saidGermanCopy["print-region.suggested_inner_bounds_check_letters_and_borders_the"],"Suggested inner bounds. Check letters and borders, then review the selected strokes.");
    }catch(error){warning.textContent=error.message;}
    finally{dialog.inert=false;if(dialog.open)inset.focus({preventScroll:true});}
  });
  const dialog=el("dialog",{className:"print-region","aria-label":copy(saidGermanCopy["print-region.adjust_region"],"Adjust region")},
    el("h3",{},copy(saidGermanCopy["print-region.adjust_region"],"Adjust region")),
    el("p",{},copy(saidGermanCopy["print-region.drag_in_the_image_or_select_a_corner_arrow_keys_move"],"Drag in the image or select a corner. Arrow keys move one pixel, Shift and arrow keys move ten.")),
    canvas,info,warning,
    bar(mode,button(copy(saidGermanCopy["print-region.left"],"Left"),()=>step(-1,0)),button(copy(saidGermanCopy["print-region.right"],"Right"),()=>step(1,0)),button(copy(saidGermanCopy["print-region.up"],"Up"),()=>step(0,-1)),button(copy(saidGermanCopy["print-region.down"],"Down"),()=>step(0,1))),
    el("p",{},row.strokes?copy(saidGermanCopy["print-region.said_keeps_selected_strokes_if_the_same_pixels_are_r"],"SAID keeps selected strokes if the same pixels are repaired."):copy(saidGermanCopy["print-region.text_and_style_are_preserved_the_mask_follows_the_fr"],"Text and style are preserved. The mask follows the frame.")),
    bar((!row.shape||row.shape==="rect")&&inset,save,button(copy(saidGermanCopy["print-region.reset"],"Reset"),()=>{drag=null;box=original;draw(true);}),button(copy(saidGermanCopy["print-region.cancel"],"Cancel"),()=>dialog.close())));

  function handles(){
    return Object.keys(corners).map(key=>({key,
      x:ox+(box.x+(key.endsWith("e")?box.w:0))*scale,
      y:oy+(box.y+(key.startsWith("s")?box.h:0))*scale}));
  }
  function draw(fit=false){
    const w=canvas.clientWidth,h=canvas.clientHeight;
    if(!w||!h)return;
    if(fit){
      scale=Math.min((w-48)/box.w,(h-48)/box.h,16)*0.78;
      scale=Math.max(0.01,scale);
      ox=w/2-(box.x+box.w/2)*scale;
      oy=h/2-(box.y+box.h/2)*scale;
    }
    const ratio=Math.min(2,window.devicePixelRatio||1);
    ctx.setTransform(ratio,0,0,ratio,0,0);
    ctx.clearRect(0,0,w,h);
    ctx.save();ctx.translate(ox,oy);ctx.scale(scale,scale);
    ctx.imageSmoothingEnabled=scale<2;
    ctx.drawImage(image,0,0);
    ctx.lineWidth=2/scale;
    ctx.strokeStyle="#0086c4";
    for(const other of rows)if(other!==row)outline(ctx,other);
    ctx.strokeStyle="#ff752e";
    outline(ctx,{...row,...box});
    if(row.shape&&row.shape!=="rect"){
      ctx.setLineDash([4/scale,4/scale]);
      ctx.strokeRect(box.x,box.y,box.w,box.h);
    }
    ctx.restore();
    for(const handle of handles()){
      ctx.beginPath();ctx.arc(handle.x,handle.y,7,0,Math.PI*2);
      ctx.fillStyle=handle.key===mode.value?"#ff752e":"#fff";ctx.fill();
      ctx.strokeStyle="#202733";ctx.lineWidth=2;ctx.stroke();
    }
    if(lastBox!==box){warning.textContent="";save.textContent=tr(saidGermanCopy["print-region.apply_bounds"],"Apply bounds");resetFor=null;lastBox=box;}
    info.textContent="X "+box.x+" · Y "+box.y+" · "+box.w+" × "+box.h+tr(saidGermanCopy["print-region._pixels"]," pixels");
    save.disabled=Object.keys(original).every(key=>box[key]===original[key]);
  }
  mode.onchange=()=>draw();
  canvas.onkeydown=e=>{
    const delta={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[e.key];
    if(delta){e.preventDefault();step(...delta.map(v=>v*(e.shiftKey?10:1)));}
  };
  canvas.onpointerdown=e=>{
    if(drag||e.button!==0)return;
    const rect=canvas.getBoundingClientRect();
    const distance=p=>Math.hypot(p.x+rect.left-e.clientX,p.y+rect.top-e.clientY);
    const handle=handles().sort((a,b)=>distance(a)-distance(b))[0];
    const action=distance(handle)<=16?handle.key:mode.value;
    canvas.setPointerCapture(e.pointerId);
    drag={id:e.pointerId,x:e.clientX,y:e.clientY,box,action};
  };
  canvas.onpointermove=e=>{
    if(drag?.id!==e.pointerId)return;
    box=transform(drag.box,drag.action,Math.round((e.clientX-drag.x)/scale),Math.round((e.clientY-drag.y)/scale),image);
    draw();
  };
  canvas.onpointerup=e=>{
    if(drag?.id!==e.pointerId)return;
    canvas.onpointermove(e);
    drag=null;
    draw(true);
  };
  canvas.onlostpointercapture=canvas.onpointercancel=e=>{
    if(drag?.id===e.pointerId){box=drag.box;drag=null;draw(true);}
  };
  const observer=new ResizeObserver(()=>{
    if(drag){box=drag.box;drag=null;}
    const ratio=Math.min(2,window.devicePixelRatio||1);
    canvas.width=Math.round(canvas.clientWidth*ratio);
    canvas.height=Math.round(canvas.clientHeight*ratio);
    draw(true);
  });
  dialog.oncancel=e=>{if(dialog.inert)e.preventDefault();};
  dialog.onclose=()=>{observer.disconnect();dialog.remove();};
  root.append(dialog);
  dialog.showModal();
  observer.observe(canvas);
}
