import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {el,button,icon} from "./dom.js";

export function texturePreview(binding,request,l) {
  const body=el("section",{className:"stack texture-preview"},
    el("h1",{},icon("texture")," ",l(saidGermanCopy["texture-preview.texture_preview"],"Texture preview")),
    el("strong",{},binding.name," · ",binding.table," · ",binding.language),
    el("small",{},l(saidGermanCopy["texture-preview.local_cpu_processing_the_original_stays_intact_no_up"],
      "Local CPU processing. The original stays intact. No upload.")));
  const controls=el("div",{className:"row"});
  const status=el("p",{role:"status"});
  const messages={
    ready:l(saidGermanCopy["texture-preview.image_and_translations_are_connected_"],"Image and translations are connected."),
    working:l(saidGermanCopy["texture-preview.reading_and_checking_text_"],"Reading and checking text…"),
    changed:l(saidGermanCopy["texture-preview.input_changed_restart_with_the_current_files_"],"Input changed. Restart with the current files."),
    unavailable:l(saidGermanCopy["texture-preview.install_the_said_texture_extra_"],"Install the SAID texture extra."),
    model:l(saidGermanCopy["texture-preview.set_up_pp_ocrv6_under_models_and_retry_an_explicit_l"],
      "Set up PP-OCRv6 under Models and retry. An explicit launch path takes priority."),
    failed:l(saidGermanCopy["texture-preview.check_model_font_and_files_before_restarting_"],"Check model, font and files before restarting."),
    review:l(saidGermanCopy["texture-preview.no_verified_preview_check_the_source_strings_in_your"],
      "No verified preview. Check the source strings in your translation file."),
    preview:l(saidGermanCopy["texture-preview.compare_original_and_translation_the_svg_includes_th"],
      "Compare original and translation. The SVG includes the original image.")
  };
  body.append(status,controls);
  function draw(state) {
    controls.replaceChildren();
    status.textContent=messages[state] || messages.failed;
    if(state==="ready") controls.append(button([icon("play"),l(saidGermanCopy["texture-preview.create_preview"],"Create preview")],()=>load(true)));
    if(state==="working") controls.append(el("progress",{"aria-label":messages.working}));
    if(state==="model" || state==="failed") controls.append(el("a",{href:"#/models"},l(saidGermanCopy["texture-preview.set_up_models"],"Set up models")));
    if(state==="model") controls.append(button(l(saidGermanCopy["texture-preview.retry"],"Retry"),()=>load(true)));
    if(state!=="preview") return;
    const original=el("img",{alt:binding.name,src:"/api/texture/original"});
    const repair=el("img",{alt:"",src:"/api/texture/repair"});
    const text=el("img",{alt:"",src:"/api/texture/text"});
    const stage=el("div",{className:"texture-stage"},original,repair,text);
    const download=el("a",{href:"/api/texture/svg",download:"preview.svg"},icon("layers")," ",l(saidGermanCopy["texture-preview.download_svg"],"Download SVG"));
    const png=el("a",{href:"/api/texture/result",download:"texture.png"},icon("layers")," ",l(saidGermanCopy["texture-preview.save_texture_as_png"],"Save texture as PNG"));
    for(const img of [original,repair,text]) img.onerror=()=>{
      stage.hidden=download.hidden=png.hidden=true;
      status.textContent=l(saidGermanCopy["texture-preview.image_changed_or_unreadable_restart_the_session_"],"Image changed or unreadable. Restart the session.");
    };
    const labels=[l("Original","Original"),l(saidGermanCopy["texture-preview.without_lettering"],"Without lettering"),l(saidGermanCopy["texture-preview.translation"],"Translation")];
    const actions=labels.map((name,i)=>button(name,()=>select(i)));
    function select(i){
      repair.hidden=i===0;
      text.hidden=i!==2;
      actions.forEach((item,n)=>item.setAttribute("aria-pressed",String(i===n)));
    }
    controls.append(...actions,png,download);
    select(2);
    body.append(stage);
  }
  async function load(start=false) {
    draw("working");
    try {
      const {state}=await request("/api/texture",start?{action:"preview"}:undefined);
      draw(state);
      if(state==="working") setTimeout(()=>{if(body.isConnected) load();},750);
    } catch {
      status.textContent=l(saidGermanCopy["texture-preview.status_unavailable_"],"Status unavailable.");
      controls.replaceChildren(button(l(saidGermanCopy["texture-preview.check_status"],"Check status"),()=>load()));
    }
  }
  load();
  return body;
}
