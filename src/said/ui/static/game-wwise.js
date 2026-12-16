import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {button, el, field} from "./dom.js";

export function wwiseTools(base, request, l, writable) {
  const box=el("fieldset",{className:"stack io-controls"});
  const status=el("p",{role:"status"});
  const details=el("details",{},el("summary",{},l(saidGermanCopy["game-wwise.replace_voices_wwise"],"Replace voices · Wwise")),box,status);
  const source=el("select");
  const search=el("input",{type:"search",maxLength:160,
    onkeydown:e=>{if(e.key==="Enter"){e.preventDefault();load(0);}},
    oninput:()=>rows.replaceChildren()});
  const adapt=el("input",{type:"checkbox"});
  const rows=el("div",{className:"stack"});
  const review=el("div",{className:"stack"});
  let page, draft, loaded=false;
  const call=(action,body)=>request(base+"/wwise",{action,...body});
  const clear=()=>{draft=null;review.replaceChildren();adapt.disabled=false;};
  function reset(){
    clear();page=null;rows.replaceChildren();status.textContent="";
  }
  async function busy(fn,error) {
    if(box.disabled)return;
    box.disabled=true;
    status.textContent=l(saidGermanCopy["game-wwise.please_wait_"],"Please wait…");
    try{await fn();}
    catch{reset();status.textContent=error;}
    finally{box.disabled=false;const target=status.textContent?(review.firstElementChild||status):(rows.firstElementChild||source);if(target!==source)target.tabIndex=-1;
      target.focus();
      if(target===review.firstElementChild)review.scrollIntoView({block:"center"});
    }
  }
  const binding=()=>({source:source.value,scan:page.scan,pin:page.pin,token:draft?.token||""});
  function save(){
    return busy(async()=>{
      const answer=await call("pack",{...binding(),revision:draft.revision});
      reset();
      status.textContent=l(saidGermanCopy["game-wwise.copy_verified_not_yet_tested_in_game_"],"Copy verified. Not yet tested in game.");
      review.append(el("code",{},answer.path));
    },l(saidGermanCopy["game-wwise.no_copy_released_check_bank_and_wavs_again_"],"No copy released. Check bank and WAVs again."));
  }
  function pick(id){
    return busy(async()=>{
      const result=await call("pick",{...binding(),id,adapt:adapt.checked});
      if(result.cancelled){status.textContent=l(saidGermanCopy["game-wwise.selection_cancelled_"],"Selection cancelled.");return;}
      draft=result;
      adapt.disabled=true;
      status.textContent=l(saidGermanCopy["game-wwise.wav_verified_"],"WAV verified.");
      review.replaceChildren(el("strong",{},l(saidGermanCopy["game-wwise.proposed_changes"],"Proposed changes")),
        ...draft.entries.map(r=>el("div",{},"#"+r.id+" · "+r.name+(r.short_name?" → "+r.short_name:"")+(r.adapted?l(saidGermanCopy["game-wwise._converted"]," · converted"):""))),
        el("small",{},l(saidGermanCopy["game-wwise.confirm_ids_against_your_dialogue_list_language_alon"],
          "Confirm IDs against your dialogue list. Language alone does not identify a voice.")),
        button(l(saidGermanCopy["game-wwise.save_a_full_copy_of_the_bank"],"Save a full copy of the bank"),save),
        button(l(saidGermanCopy["game-wwise.discard_selection"],"Discard selection"),()=>{clear();status.textContent="";}));
    },l(saidGermanCopy["game-wwise.selection_reset_check_wav_length_and_bank_the_frame_"],
        "Selection reset. Check WAV, length and bank. The frame count must match."));
  }
  function labels(row) {
    return [
      row.short_name && el("strong",{},row.short_name),
      ...row.events.map(e=>el("small",{},l(saidGermanCopy["game-wwise.event"],"Event")+" "+e.id+" · "+e.name)),
      row.event_count>row.events.length && el("small",{},"+"+(row.event_count-row.events.length)+l(saidGermanCopy["game-wwise._more_events"]," more events"))
    ];
  }
  function load(offset){
    const q=search.value.trim();
    return busy(async()=>{
      const next=await call("list",{source:source.value,offset,query:q});
      if(page && (page.scan!==next.scan || page.pin!==next.pin))throw Error();
      page=next;
      const end=offset+next.entries.length;
      const reasons={metadata:l(saidGermanCopy["game-wwise.full_localized_file_unverified"],"Full localized file unverified"),
        size:l(saidGermanCopy["game-wwise.file_too_large"],"File too large"),format:l(saidGermanCopy["game-wwise.unsupported_pcm16_format"],"Unsupported PCM16 format")};
      if(!next.entries.length){
        rows.replaceChildren(el("p",{role:"status"},l(saidGermanCopy["game-wwise.no_matches_in_this_bank_metadata_"],"No matches in this bank metadata.")));
        status.textContent="";
        return;
      }
      rows.replaceChildren(el("strong",{},next.count===1?l(saidGermanCopy["game-wwise.one_match"],"One match"):(offset+1)+"–"+end+" / "+next.count),
        ...next.entries.map(r=>el("div",{className:"stack"},labels(r),el("span",{},"#"+r.id+" · "+
          (r.eligible?[r.language,r.rate+" Hz",r.channels===1?"Mono":"Stereo",r.frames+" Frames"].join(" · "):reasons[r.reason])),
          writable && r.eligible && button(l(saidGermanCopy["game-wwise.choose_wav"],"Choose WAV")+" #"+r.id,()=>pick(r.id)))),
        el("div",{className:"row"},offset>0 && button(l(saidGermanCopy["game-wwise.back"],"Back"),()=>load(offset-30)),
          end<next.count && button(l(saidGermanCopy["game-wwise.next"],"Next"),()=>load(end))));
      status.textContent="";
    },l(saidGermanCopy["game-wwise.bank_changed_or_unreadable_check_for_one_matching_so"],
      "Bank changed or unreadable. Check for one matching SoundBanksInfo.xml or .json in the bank folder or an ancestor."));
  }
  source.onchange=()=>{search.value="";reset();};
  details.ontoggle=()=>{
    if(!details.open || loaded)return;
    busy(async()=>{
      const answer=await call("sources",{});
      if(!answer.sources.length)throw Error();
      source.replaceChildren(...answer.sources.map(row=>el("option",{value:row.id},row.name)));
      box.replaceChildren(field(l(saidGermanCopy["game-wwise.soundbank"],"SoundBank"),source),
        writable?el("label",{},adapt," ",l(saidGermanCopy["game-wwise.match_wav_to_pcm16_original_without_trimming"],"Match WAV to PCM16 original without trimming")):
          el("small",{},l(saidGermanCopy["game-wwise.start_with_a_work_folder_work_dir_to_export_"],"Start with a work folder (--work-dir) to export.")),
        field(l(saidGermanCopy["game-wwise.media_id_filename_or_event"],"Media ID, filename or event"),search),
        button(l(saidGermanCopy["game-wwise.show_entries"],"Show entries"),()=>load(0)),review,rows);
      loaded=true;status.textContent="";
    },l(saidGermanCopy["game-wwise.no_bank_available_rescan_the_game_"],"No bank available. Rescan the game."));
  };
  return el("div",{className:"games-iostore games-wwise"},details);
}
