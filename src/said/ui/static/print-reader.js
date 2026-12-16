import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {el,button} from "./dom.js";

const permitted=new Set("article section aside header footer main div span p pre code blockquote figure figcaption em strong i b u s small sup sub h1 h2 h3 h4 h5 h6 ul ol li dl dt dd ruby rb rt rp br wbr hr table thead tbody tr th td".split(" "));

function paintLabel(context,item,bounds,labels,warnings,tr){
  const [x,y,w,h]=bounds;
  const align={start:0,middle:.5,end:1}[item.anchor];
  const size=item.size;
  context.save();
  context.font=item.weight+" "+size+"px "+item.family;
  context.fillStyle=item.color;
  context.direction="ltr";
  const extent={l:Infinity,t:Infinity,r:-Infinity,b:-Infinity};
  function draw(text,px,py){
    const m=context.measureText(text);
    extent.l=Math.min(extent.l,px-m.actualBoundingBoxLeft);
    extent.r=Math.max(extent.r,px+m.actualBoundingBoxRight);
    extent.t=Math.min(extent.t,py-m.actualBoundingBoxAscent);
    extent.b=Math.max(extent.b,py+m.actualBoundingBoxDescent);
    context.fillText(text,px,py);
  }
  if(item.vertical){
    context.textAlign="center";
    context.textBaseline="middle";
    const glyphs=Array.from(item.text);
    glyphs.forEach((g,i)=>draw(g,item.x,item.y+size*(i+.5-glyphs.length*align)));
  }else{
    context.textAlign="left";
    draw(item.text,item.x-align*context.measureText(item.text).width,item.y);
  }
  context.restore();
  const name="„"+item.text.slice(0,45)+"“";
  if(extent.l<x||extent.r>x+w||extent.t<y||extent.b>y+h)warnings.push(tr(saidGermanCopy["print-reader.beyond_the_page_edge_"],"Beyond the page edge · ")+name);
  const other=labels.find(o=>o.l<extent.r&&o.r>extent.l&&o.t<extent.b&&o.b>extent.t);
  if(other)warnings.push(tr(saidGermanCopy["print-reader.possible_overlap_between_"],"Possible overlap between ")+other.name+tr(saidGermanCopy["print-reader._and_"]," and ")+name);
  labels.push({...extent,name,line:item.line,text:item.text});
}

function locate(shadow,text){
  const fold=s=>s.replace(/\s+/gu,"");
  const needle=fold(text);
  if(!needle)return null;
  const walker=document.createTreeWalker(shadow,NodeFilter.SHOW_TEXT);
  const runs=[];
  let content="";
  while(walker.nextNode()){
    const item=walker.currentNode;
    if(item.parentElement?.closest("rt,rp"))continue;
    const value=fold(item.data);
    if(!value)continue;
    content+=value;
    runs.push({item,end:content.length});
  }
  const pos=content.indexOf(needle);
  if(pos<0||content.indexOf(needle,pos+1)>=0)return null;
  const run=runs.find(t=>t.end>pos);
  const range=document.createRange();
  range.selectNodeContents(run.item);
  return range;
}

const englishNotes=new Map([
  [saidGermanCopy["print-reader.install_the_print_reader_sdk_option_to_preview_book_"],"Install the print-reader SDK option to preview book styles."],
  [saidGermanCopy["print-reader.a_style_sheet_was_skipped_"],"A style sheet was skipped."],
  [saidGermanCopy["print-reader.a_local_style_was_skipped_"],"A local style was skipped."],
  [saidGermanCopy["print-reader.install_the_print_reader_sdk_option_to_preview_book__2"],"Install the print-reader SDK option to preview book images."],
  [saidGermanCopy["print-reader.svg_is_shown_as_text_without_graphic_positioning_"],"SVG is shown as text without graphic positioning."],
  [saidGermanCopy["print-reader.some_styles_were_skipped_"],"Some styles were skipped."],
  [saidGermanCopy["print-reader.at_least_one_image_could_not_be_displayed_"],"At least one image could not be displayed."]
]);

export function chapterDialog(root,api,entry,sourceText,editedText,tr,editLine,numberOf){
  const host=el("div",{className:"book-window"});
  const shadow=host.attachShadow({mode:"open"});
  const info=el("p",{role:"status"});
  let anchor=null,positionIndex=null,count=0,originalMode=false;
  const previous=button(tr(saidGermanCopy["print-reader.previous_section"],"Previous section"),()=>read(originalMode,positionIndex-1),{disabled:true});
  const next=button(tr(saidGermanCopy["print-reader.next_section"],"Next section"),()=>read(originalMode,positionIndex+1),{disabled:true});
  const jump=button(tr(saidGermanCopy["print-reader.go_to_passage"],"Go to passage"),()=>{
    if(!anchor)return;
    const area=host.getBoundingClientRect();
    const rect=anchor.getClientRects()[0];
    if(!rect)return;
    if(rect.top<area.top||rect.bottom>area.bottom||rect.top>area.top+area.height*.5)
      host.scrollTop+=rect.top-area.top-24;
    if(rect.left<area.left||rect.right>area.right)
      host.scrollLeft+=rect.left-area.left-area.width/2;
  },{disabled:true});
  const actions=el("div",{hidden:true});
  let loading=false;
  function edit(index){
    if(loading||!dialog.open||!Number.isInteger(index)||!editLine)return;
    dialog.close();
    editLine(index);
  }
  const source=button("Original",()=>read(true));
  const output=button(tr(saidGermanCopy["print-reader.export_preview"],"Export preview"),()=>read(false));
  const dialog=el("dialog",{className:"print-chapter","aria-label":tr(saidGermanCopy["print-reader.chapter_preview"],"Chapter preview")},
    el("div",{className:"print-bar"},source,output,jump,button(tr(saidGermanCopy["print-reader.close"],"Close"),()=>dialog.close())),
    el("div",{className:"print-bar"},previous,next),
    el("small",{},tr(saidGermanCopy["print-reader.basic_book_styles_links_disabled_fonts_and_line_brea"],"Basic book styles · Links disabled · Fonts and line breaks may differ.")),
    info,actions,host);
  const position=()=>host.scrollTop/Math.max(1,host.scrollHeight-host.clientHeight);
  async function read(original,index=positionIndex){
    loading=true;
    actions.hidden=true;actions.replaceChildren();
    const ratio=index===positionIndex?position():0;
    previous.disabled=next.disabled=source.disabled=output.disabled=jump.disabled=true;
    info.textContent=tr(saidGermanCopy["print-reader.loading_chapter_"],"Loading chapter …");
    try{
      const data=await api("chapter_view",{...entry,original,position:index});
      if(!dialog.isConnected)return;
      const frames=new Map();
      const warnings=[],matches=[],available=[];
      try{
        for(const [key,value] of Object.entries(data.images)){
          const bytes=Uint8Array.from(atob(value),c=>c.charCodeAt(0));
          frames.set(key,await createImageBitmap(new Blob([bytes]),{imageOrientation:"none"}));
        }
        function render(item){
          if(typeof item==="string")return document.createTextNode(item);
          if(item.tag==="frame"){
            const [x,y,w,h]=item.bounds;
            const factor=Math.min(1,1600/Math.max(w,h));
            const width=Math.max(1,Math.round(w*factor)),height=Math.max(1,Math.round(h*factor));
            const view=el("canvas",{width,height,role:"img","aria-label":item.children.map(c=>c.alt||c.text).filter(Boolean).join(" · ")||"Buchseite"});
            view.style.maxWidth="100%";view.style.height="auto";view.style.display="block";view.style.marginInline="auto";
            const ctx=view.getContext("2d");
            ctx.scale(width/w,height/h);ctx.translate(-x,-y);
            const labels=[];
            for(const image of item.children){
              if(image.tag==="label"){
                paintLabel(ctx,image,item.bounds,labels,warnings,tr);
                if(image.line===data.cursor)matches.push(view);
                continue;
              }
              const frame=frames.get(image.key);
              if(!frame)continue;
              let [dx,dy,dw,dh]=image.box;
              if(!image.stretch){
                const k=Math.min(dw/frame.width,dh/frame.height);
                dx+=(dw-k*frame.width)/2;dy+=(dh-k*frame.height)/2;
                dw=k*frame.width;dh=k*frame.height;
              }
              ctx.drawImage(frame,dx,dy,dw,dh);
            }
            const choices=labels.filter(item=>Number.isInteger(item.line));
            if(choices.length){
              available.push(...choices);
              view.style.cursor="pointer";
              view.onclick=event=>{
                const rect=view.getBoundingClientRect();
                const px=x+(event.clientX-rect.left)*w/rect.width;
                const py=y+(event.clientY-rect.top)*h/rect.height;
                const hits=labels.filter(t=>t.l<=px&&px<=t.r&&t.t<=py&&py<=t.b);
                if(hits.length===1&&Number.isInteger(hits[0].line))edit(hits[0].line);
                else if(hits.length>1)info.textContent=tr(saidGermanCopy["print-reader.labels_overlap_choose_one_from_the_list_"],"Labels overlap. Choose one from the list.");
              };
            }
            return view;
          }
          if(item.tag==="image"){
            const frame=frames.get(item.key);
            if(!frame)return el("span",{lang:item.lang,dir:item.dir},item.alt||tr(saidGermanCopy["print-reader._image_"],"[Image]"));
            const canvas=el("canvas",{lang:item.lang,dir:item.dir,width:frame.width,height:frame.height,role:"img","aria-label":item.alt||tr(saidGermanCopy["print-reader.book_image"],"Book image")});
            canvas.style.maxWidth="100%";
            canvas.style.height="auto";
            canvas.getContext("2d").drawImage(frame,0,0);
            return canvas;
          }
          const node=document.createElement(permitted.has(item.tag)?item.tag:"span");
          if(item.dir)node.dir=item.dir;
          if(typeof item.lang==="string")node.lang=item.lang;
          if(item.link)node.style.textDecoration="underline";
          for(const [key,val] of Object.entries(item.style||{}))node.style.setProperty(key,val);
          for(const child of item.children||[])node.append(render(child));
          return node;
        }
        if(!dialog.isConnected)return;
        shadow.replaceChildren(data.tree?render(data.tree):"");
        source.setAttribute("aria-pressed",String(original));
        output.setAttribute("aria-pressed",String(!original));
        positionIndex=data.position;count=data.count;originalMode=original;
        if(available.length){
          const pick=el("select",{"aria-label":tr(saidGermanCopy["print-reader.edit_label"],"Edit label")},
            available.map(item=>el("option",{value:item.line},numberOf(item.line)+" · "+item.text)));
          if(available.some(item=>item.line===data.cursor))pick.value=String(data.cursor);
          actions.append(el("div",{className:"print-bar"},pick,
            button(tr(saidGermanCopy["print-reader.go_to_translation"],"Go to translation"),()=>edit(Number(pick.value)))));
          actions.hidden=false;
        }
        anchor=data.active?locate(shadow,original?sourceText:editedText):null;
        if(matches.length){
          if(matches.length===1){anchor=document.createRange();anchor.selectNode(matches[0]);}
          else anchor=null;
        }
        jump.disabled=!anchor;
        info.textContent=[tr(saidGermanCopy["print-reader.section_"],"Section ")+(positionIndex+1)+tr(saidGermanCopy["print-reader._of_"]," of ")+count,data.path,...(data.tree?.lang?[tr(saidGermanCopy["print-reader.chapter_language_"],"Chapter language ")+data.tree.lang]:[]),...data.notes.map(note=>tr(note,englishNotes.get(note)||note)),...(anchor||!data.active?[]:[tr(saidGermanCopy["print-reader.could_not_identify_a_unique_passage_"],"Could not identify a unique passage.")])].join(" · ");
        for(const warning of warnings.slice(0,3))info.append(el("br"),el("strong",{},warning));
        if(warnings.length>3)info.append(el("br"),tr(saidGermanCopy["print-reader.more_warnings_"],"More warnings ")+(warnings.length-3));
        host.scrollTop=ratio*(host.scrollHeight-host.clientHeight);
        if(anchor)jump.click();
      }finally{for(const frame of frames.values())frame.close();}
    }catch(error){shadow.replaceChildren();anchor=null;info.textContent=tr(error.message,error.body?.error_en||error.message);}
    finally{loading=false;source.disabled=output.disabled=false;previous.disabled=!positionIndex;next.disabled=positionIndex===null||positionIndex>=count-1;}
  }
  dialog.onclose=()=>dialog.remove();
  root.append(dialog);
  dialog.showModal();
  read(false);
}
