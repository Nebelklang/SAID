import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
// Native export uses a verified template. A pasted folder stays on the loopback connection.
const sha = /^[a-f0-9]{64}$/;
const format = /^(csv|tsv|json|po|xlf|xliff|resx|srt|vtt|webvtt|fcproj)$/;

export function formatExportControl({project, request, token, active, confirmSaved, notice, bilingual,
                                     sessionExpired, doc = document, send = fetch, urls = URL}) {
  if (!/^[a-f0-9]{20}$/.test(project)) throw new Error("invalid workspace");
  const path = "/api/workspaces/" + project + "/format-export";
  const node = doc.createElement("span");
  const select = doc.createElement("select");
  const submit = doc.createElement("button");
  const label = bilingual(saidGermanCopy["project-format-export.download_original_format"], "Download original format");
  select.setAttribute("aria-label", bilingual(saidGermanCopy["project-format-export.file_to_export"], "File to export"));
  submit.type = "button";
  submit.textContent = label;
  submit.title = bilingual(saidGermanCopy["project-format-export.confirm_the_original_folder_the_template_stays_uncha"],
                           "Confirm the original folder. The template stays unchanged.");
  const folder=doc.createElement("input");
  folder.type="text";
  folder.autocomplete="off";
  folder.className="return-folder";
  folder.maxLength=400;
  folder.placeholder=bilingual(saidGermanCopy["project-format-export.choose_original_folder_or_paste_its_path"],"Choose original folder or paste its path");
  folder.setAttribute("aria-label",folder.placeholder);
  folder.hidden=true;
  const layout=doc.createElement("select");
  layout.className="subtitle-layout";
  layout.setAttribute("aria-label",bilingual(saidGermanCopy["project-format-export.subtitle_layout"],"Subtitle layout"));
  const note=doc.createElement("small");
  note.className="subtitle-note";
  const subtitleNote=bilingual(saidGermanCopy["project-format-export.the_translated_template_requires_identical_time_wind"],
    "The translated template requires identical time windows. Both originals stay unchanged.");
  note.hidden=layout.hidden=true;
  node.className = "native-export";
  note.setAttribute("role", "status");
  const defaultTitle = submit.title;
  node.append(select, layout, note, folder, submit);
  node.hidden = true;
  let version = null, choices, pending = false, epoch = 0;
  const alive = id => epoch === id && node.isConnected && active();
  const fail = () => notice(bilingual(saidGermanCopy["project-format-export.export_unavailable_check_approval_and_original_folde"],
                                      "Export unavailable. Check approval and original folder."));

  // JSON has one native layout: the imported translation. The standard export stays separate.
  const blocked = new Map();
  let blockedStamp;
  const isJson = item => item?.format === "json" && item.reference === "json";
  const targetSelected = item => isJson(item) || (!!item?.reference && layout.selectedIndex === 1);
  function jsonReason(code) {
    if (code === "jsonKeys") return bilingual(
      saidGermanCopy["project-format-export.both_files_must_have_the_same_unique_json_keys_"],
      "Both files must have the same unique JSON keys.");
    if (code === "jsonLanguage") return bilingual(
      saidGermanCopy["project-format-export.the_json_template_language_does_not_match_the_projec"],
      "The JSON template language does not match the project's target language.");
    if (code === "jsonTemplate") return bilingual(
      saidGermanCopy["project-format-export.one_of_the_two_json_files_contains_invalid_entries_"],
      "One of the two JSON files contains invalid entries.");
    return "";
  }
  function showJson(item) {
    const reason = blocked.get(item.part);
    layout.hidden = true;
    note.hidden = false;
    note.textContent = reason ? bilingual(
      saidGermanCopy["project-format-export.label"] + reason + saidGermanCopy["project-format-export.label_2"],
      "Target template locked. " + reason + " Check both files and import the pair again. The standard text export remains available.") :
      bilingual(saidGermanCopy["project-format-export.translation_json_reviewed_text_in_a_copy_of_the_prev"],
                "translation.json · Reviewed text in a copy of the previous translation. The target order and comments are preserved. Both originals stay unchanged.");
    submit.textContent = bilingual(saidGermanCopy["project-format-export.download_target_template_json"], "Download target template · JSON");
    submit.disabled = pending || !!reason;
    submit.title = note.textContent;
  }

  async function update(next) {
    const candidate = next?.action === "download" && typeof next.version === "string" &&
      sha.test(next.version) ? next.version : null;
    if (candidate === version) return;
    const id = ++epoch;
    version = candidate;
    choices = undefined;
    node.hidden = true;
    select.replaceChildren();
    if (!candidate || !active()) return;
    try {
      const result = await request(path, {action: "options", version: candidate});
      if (!alive(id)) return;
      if (typeof result.stamp !== "string" || !sha.test(result.stamp) ||
          !Array.isArray(result.items) || !result.items.length || result.items.length > 16) return;
      const seen = new Set();
      const subtitle=/^(srt|vtt|webvtt)$/;
      for (const {part, format: ext, reference} of result.items) {
        if (ext === "json" && reference !== "json") return;
        if(reference!==undefined && !(typeof reference==="string" &&
          ((subtitle.test(reference) && subtitle.test(ext)) || (["resx","json"].includes(ext) && reference===ext))))return;
        if (typeof ext !== "string" || !format.test(ext) || seen.has(part) ||
            !(part === null ? result.items.length === 1 : Number.isInteger(part) && part >= 1 && part <= 16)) return;
        seen.add(part);
        const item = doc.createElement("option");
        item.textContent = (part === null ? "" : bilingual(saidGermanCopy["project-format-export.part_"], "Part ") + part + " · ") + ext.toUpperCase() +
          (ext === "json" ? bilingual(saidGermanCopy["project-format-export._target_template"], " · Target template") : "");
        select.append(item);
      }
      if (result.stamp !== blockedStamp) {
        blocked.clear();
        blockedStamp = result.stamp;
      }
      choices = result;
      folder.hidden=!result.needs_folder;
      if(folder.hidden)folder.value="";
      select.selectedIndex = 0;
      select.hidden = result.items.length === 1 && result.items[0].part === null;
      const setLabel=()=>{
        const item=result.items[select.selectedIndex];
        if (isJson(item)) return showJson(item);
        const target=targetSelected(item);
        submit.textContent=target?bilingual(saidGermanCopy["project-format-export.download_using_translated_layout"],"Download using translated layout")+" · "+item.reference.toUpperCase():
          select.hidden?label+" · "+item.format.toUpperCase():label;
      };
      const layouts=()=>{
        const item=result.items[select.selectedIndex];
        submit.disabled = pending;
        submit.title = defaultTitle;
        note.hidden=layout.hidden=!item?.reference;
        layout.replaceChildren();
        if(item?.reference && !isJson(item)){
          const resx=item.format==="resx";
          layout.setAttribute("aria-label",resx?bilingual(saidGermanCopy["project-format-export.resx_template"],"RESX template"):bilingual(saidGermanCopy["project-format-export.subtitle_layout"],"Subtitle layout"));
          note.textContent=resx?bilingual(saidGermanCopy["project-format-export.both_files_need_the_same_keys_the_selected_resx_file"],
            "Both files need the same keys. The selected RESX file supplies the order and comments."):subtitleNote;
          for(const [text,ext] of [[bilingual(saidGermanCopy["project-format-export.source_layout"],"Source layout"),item.format],
              [bilingual(saidGermanCopy["project-format-export.existing_translation_layout"],"Existing translation layout"),item.reference]]){
            const row=doc.createElement("option");
            row.textContent=text+" · "+ext.toUpperCase();
            layout.append(row);
          }
          layout.selectedIndex=0;
        }
        setLabel();
      };
      select.onchange=layouts;
      layout.onchange=setLabel;
      layouts();
      if(select.hidden && result.items[0].format==="fcproj"){
        submit.textContent=bilingual(saidGermanCopy["project-format-export.project_copy_with_dialogue_notes"],"Project copy with dialogue notes");
        note.hidden=false;
        note.textContent=submit.title=bilingual(
          saidGermanCopy["project-format-export.translation_fcproj_private_copy_with_original_paths_"],
          "translation.fcproj · Private copy with original paths. Only dialogue notes change. Audio and subtitles stay unchanged. Keep the original.");
      }
      node.hidden = false;
    } catch (error) {
      // An ordinary text job or a previous session need not have an original.
      if (alive(id) && error.status !== 403) version = null;
    }
  }

  submit.onclick = async () => {
    const id = epoch;
    const item = choices?.items[select.selectedIndex];
    if (!alive(id) || pending || !item || node.hidden) return;
    if (blocked.has(item.part) || (item.format === "json" && !isJson(item))) return;
    const translated = targetSelected(item);
    pending = select.disabled = layout.disabled = submit.disabled = true;
    node.setAttribute("aria-busy", "true");
    try {
      if (!await confirmSaved() || !alive(id)) return;
      const csrf = token();
      if (!csrf) return;
      const requestedVersion = version;
      const response = await send(path, {
        method: "POST", mode: "same-origin", credentials: "same-origin", redirect: "error", cache: "no-store",
        headers: {"Content-Type": "application/json", "X-SAID-Token": csrf, Accept: "application/octet-stream"},
        body: JSON.stringify({action: "download", version, part: item.part, stamp: choices.stamp,
          ...(translated?{reference:true}:{}),
          ...(choices.needs_folder && folder.value.trim()?{folder:folder.value.trim().replace(/^"(.+)"$/,"$1")}:{})})
      });
      if (!alive(id) || token() !== csrf || response.status === 204) return;
      if (response.status === 403 && (await response.json()).error === "local_session_required") {
        if (alive(id) && token() === csrf) sessionExpired();
        return;
      }
      if (response.status === 409) {
        let code;
        try { code = (await response.json()).error; } catch { /* No public reason supplied. */ }
        if (!alive(id) || token() !== csrf) return;
        const reason = isJson(item) && jsonReason(code);
        if (reason) {
          blocked.set(item.part, reason);
          showJson(item);
          notice(reason);
          return;
        }
        // A refresh must not silently switch to another part or the source layout.
        const oldStamp = choices.stamp;
        version = null;
        node.hidden = true;
        await update({action: "download", version: requestedVersion});
        if (!alive(id + 1) || version !== requestedVersion || token() !== csrf) return;
        const index = choices?.items.findIndex(v => v.part === item.part && v.format === item.format &&
          v.reference === item.reference);
        if (index >= 0) {
          select.selectedIndex = index;
          select.onchange();
          if (translated && !isJson(item)) {
            layout.selectedIndex = 1;
            layout.onchange();
          }
        } else {
          node.hidden = true;
        }
        if (isJson(item) && choices?.stamp === oldStamp && index >= 0) {
          note.textContent = bilingual(
            saidGermanCopy["project-format-export.json_download_unavailable_check_the_original_folder_"],
            "JSON download unavailable. Check the original folder, both unchanged files and approval.");
          submit.title = note.textContent;
          notice(note.textContent);
        } else fail();
        return;
      }
      const filename = "translation." + (translated?item.reference:item.format);
      if (response.status !== 200 || response.headers.get("Content-Type")?.split(";")[0] !== "application/octet-stream" ||
          response.headers.get("Content-Disposition") !== 'attachment; filename="' + filename + '"') throw Error();
      const blob = await response.blob();
      if (!alive(id) || token() !== csrf) return;
      if (!blob.size || blob.size > (item.format==="fcproj"?16777216:4194304)) throw Error();
      folder.value="";
      folder.hidden=true;
      const link = doc.createElement("a");
      const url = urls.createObjectURL(blob);
      try {
        link.href = url;
        link.download = filename;
        link.click();
      } finally {
        setTimeout(() => urls.revokeObjectURL(url), 1000);
      }
    } catch {
      if (alive(id)) fail();
    } finally {
      pending = select.disabled = layout.disabled = false;
      submit.disabled = blocked.has(choices?.items[select.selectedIndex]?.part);
      node.setAttribute("aria-busy", "false");
    }
  };
  return {node, update};
}
