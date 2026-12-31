(() => {
    "use strict";
    const csrf=document.getElementById("recallToken");
    if(!csrf) return;
    const el=(tag,text,cls)=>{
        const node=document.createElement(tag);
        if(text!==undefined) node.textContent=text;
        if(cls) node.className=cls;
        return node;
    };
    let current=null, busy=false, sequence=0, readError=null;
    const states=new Set(["journal","entry","memory"]);
    const status=document.getElementById("recallNotice");
    const panel=document.getElementById("recallPanel");
    const topics=document.getElementById("recallTopics");
    let opener=null;
    function announce(msg){
        if(status) status.textContent=msg;
        const live=document.getElementById("recallLive");
        if(live) live.textContent=msg;
    }
    async function api(fields){
        const options={credentials:"same-origin",cache:"no-store"};
        if(fields!==undefined){
            options.method="POST";
            options.body=new URLSearchParams({...fields,_csrf_token:csrf.value});
        }
        const response=await fetch("/api/recall",options);
        if(response.status===401||(response.redirected&&new URL(response.url).pathname==="/login")){
            const error=new Error("Sign in again and reopen this page to check recall.");
            error.signInRequired=true;
            throw error;
        }
        const result=await response.json().catch(()=>({}));
        if(!response.ok||!result.success)throw Error(result.error||"Could not check recall. Sign in and try again.");
        if(result.profile!==csrf.dataset.profile)throw Error("The active profile changed. Reload this page.");
        return result;
    }
    function paint(b){
        const kind=b.dataset.recallKind, id=b.dataset.recallId;
        if(!id||!states.has(kind)){b.hidden=true;return;}
        b.hidden=false;
        b.classList.add("lr-switch");
        const name=kind[0].toUpperCase()+kind.slice(1)+" recall";
        if(!current){
            b.removeAttribute("aria-pressed");
            b.classList.remove("lr-off");
            b.title=readError?.message||"";
            b.disabled=busy||!readError;
            b.textContent=readError?.signInRequired?"Sign in to check recall":
                readError?"Recall · Retry":name+" · Checking";
            return;
        }
        const manual=current.manual[kind].includes(id);
        const off=current.blocked[kind].includes(id);
        b.disabled=busy;
        b.setAttribute("aria-pressed",String(!off));
        b.classList.toggle("lr-off",off);
        b.textContent=name+(off?(manual?" · Off":" · Restricted"):" · On");
        b.title=off&&!manual?"A broader restriction applies. Manage access.":"Change what friends and third-party apps can recall. Your own access stays the same.";
    }
    function bind(button,kind,id){
        if(!button)return;
        button.type="button";
        button.dataset.recallKind=kind;
        button.dataset.recallId=id||"";
        paint(button);
    }
    function button(kind,id){const b=el("button");bind(b,kind,id);return b;}
    function redraw(){
        document.querySelectorAll("[data-recall-kind]").forEach(paint);
        if(!topics||!current)return;
        topics.replaceChildren();
        const counts=current.counts;
        document.getElementById("recallCount").textContent=current.paused?
            "Topic analysis unavailable. Recall is paused for these sources.":
            counts.entries+" entries and "+counts.memories+" memories excluded.";
        for(const phrases of Object.values(current.manual.topic)){
            const li=el("li");
            li.append(el("span",phrases.join(" · ")));
            const restore=el("button","Restore","lr-link");restore.type="button";
            restore.onclick=()=>change("topic",phrases[0],false);restore.disabled=busy;
            li.append(restore);topics.append(li);
        }
        if(!topics.children.length) topics.append(el("li","No ongoing topic blocks."));
        const past=document.getElementById("recallManual");
        past.replaceChildren();
        for (const kind of states) {
            current.manual[kind].forEach((id,i)=>{
                const row=el("li");
                const display=current.labels?.[kind]?.[id]||("Saved "+kind+" "+(i+1));
                row.append(el("span",display));
                const b=el("button","Restore","lr-link");b.type="button";b.disabled=busy;
                b.onclick=()=>change(kind,id,false);
                row.append(b);past.append(row);
            });
        }
        document.getElementById("recallManualSection").hidden=!past.children.length;
    }
    async function refresh(){
        if(busy)return;
        const n=++sequence;
        try {
            const data=await api();
            if(n!==sequence)return;
            readError=null;
            current=data;redraw();
        } catch(error){
            if(n!==sequence)return;
            readError=error;
            current=null;redraw();announce(error.message);
        }
    }
    function show(b){
        opener=b;
        if(!panel.open) panel.showModal();
        void refresh();
    }
    async function change(kind,target,block,aliases){
        if(busy)return false;
        if(!current){await refresh();if(!current)return false;}
        if(!block&&!window.confirm("Restore recall for this "+kind+"? Other restrictions will still apply. Existing shares may become accessible again."))return false;
        if(block&&kind==="memory"&&!window.confirm("Hide this memory, its source and other memories from the same source from friends and third-party apps? Your own access and learning stay the same."))return false;
        sequence++;busy=true;redraw();
        try {
            const fields={kind,target,block:block?"1":"0",profile:current.profile,revision:String(current.revision)};
            if(aliases!==undefined)fields.aliases=aliases;
            current=await api(fields);
            const still=states.has(kind)&&current.blocked[kind].includes(target);
            const msg=current.paused?"Saved. Semantic matching is unavailable. Related sources stay restricted.":
                block?(kind==="topic"?"Topic blocked, including in private chats.":"Hidden from friends and third-party apps. Your access and learning stay the same."):kind==="topic"?"Topic restored. Other restrictions still apply.":
                still?"Manual block removed. A broader restriction still applies.":"Manual block removed. Other restrictions still apply.";
            announce(msg);
            if(still&&!block&&!panel.open)window.alert(msg);
            try {
                const channel = new BroadcastChannel("legacy-discover-refresh");
                channel.postMessage("recall");
                channel.close();
            } catch (_) { /* Background tabs also recheck when restored. */ }
            document.dispatchEvent(new CustomEvent("legacy:recall-changed"));
            return true;
        }catch(error){
            announce(error.message);if(!panel.open) window.alert(error.message);
            current=null;return false;
        }finally{
            busy=false;redraw();if(!current)void refresh();
        }
    }
    document.addEventListener("click",async event=>{
        const button=event.target.closest("[data-recall-kind]");
        if(!button||busy)return;
        if(!current){
            if(readError?.signInRequired){
                // Leave any unsent writing in this tab intact.
                window.open("/login","_blank","noopener,noreferrer");
            } else await refresh();
            return;
        }
        const kind=button.dataset.recallKind,id=button.dataset.recallId;
        if(!id||!states.has(kind))return;
        const initial=current.manual[kind].includes(id);
        if(!initial&&current.blocked[kind].includes(id)){
            if(window.confirm("A journal, topic or linked source already restricts this item. Keep it off independently after that restriction is lifted?")){
                await change(kind,id,true);
            } else show(button);
            return;
        }
        await change(kind,id,!initial);
    });
    panel.querySelector("[data-recall-close]").onclick=()=>panel.close();
    panel.addEventListener("close",()=>opener?.focus());
    document.getElementById("recallForm").addEventListener("submit",async e=>{
        e.preventDefault();
        const form=e.currentTarget;
        if(await change("topic",form.elements.topic.value.trim(),true,form.elements.aliases.value.trim()))form.reset();
    });
    window.LegacyRecall={button,bind,refresh,
        hasTopics(){return !!current&&Object.keys(current.manual.topic).length>0;},
        blocked(kind,id){return current?.blocked[kind]?.includes(id);}};
    window.addEventListener("pageshow",()=>void refresh());
    document.addEventListener("visibilitychange",()=>{if(!document.hidden)void refresh();});
    redraw();
})();
