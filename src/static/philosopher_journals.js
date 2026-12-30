(() => {
    "use strict";
    const root = document.getElementById("philosopher-ui");
    if (!root) return;
    const $ = id => document.getElementById(id);
    const canWrite = root.dataset.write === "true";
    const api = "/api/philosopher-journals";
    const original = "/api/journals";
    const enc = value => encodeURIComponent(value);
    const csrf = $("philosopher-csrf").value;
    const token = () => Array.from(crypto.getRandomValues(new Uint8Array(18)),b=>b.toString(16).padStart(2,"0")).join("");
    const createNode = (tag, className, text) => {
        const el = document.createElement(tag);
        if (className) el.className = className;
        if (text !== undefined) el.textContent = text;
        return el;
    };
    async function request(url, values) {
        const opts = {credentials:"same-origin",cache:"no-store"};
        if (values !== undefined) {
            opts.method = "POST";
            opts.body = new URLSearchParams({...values,_csrf_token:csrf});
        }
        const response = await fetch(url,opts);
        if (!(response.headers.get("content-type")||"").includes("application/json")) {
            throw new Error("Unable to access journals. Sign in again if your session expired.");
        }
        const data = await response.json();
        if (!response.ok || !data.success) throw new Error(data.error||"Journal request failed.");
        return data;
    }
    const modeName = mode => mode==="guided" ? "Guided questions" : "Conversational journal";
    const picker = $("philosopher-picker"), session = $("philosopher-session"), rename = $("philosopher-rename");
    const changed = (id, open=false, created=false) => document.dispatchEvent(new CustomEvent("legacy:philosopher-book-changed",{detail:{journalId:id,open,created}}));
    let books = new Map(), figures=[], selected=null, paidEnabled=false, createToken=null;
    let activeBook=null, snapshot=null, entryStatus=null, jobs=[], balance=null, pendingReply=null, busy=false;
    let renameBook=null, creating=false, lookingUp=false, preparing=false, suggestions=[];
    const entryTokens = new Map();
    let threadReady=false, threadMode=null, threadHistory=[], threadBefore=null;
    let openings={},askOnOpen=false;
    function opening(){return openings[threadMode]||null;}

    const mobilePicker=window.matchMedia?.("(max-width: 680px)");
    let pickerReturnTop=0;
    function scrollPicker(top) {
        const reduced=window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches;
        picker.scrollTo({top,behavior:reduced?"auto":"smooth"});
    }

    function shortName(figure) {
        return figure.id === "miyamoto-musashi" || figure.display_name.toLowerCase()==="miyamoto musashi" ? "Musashi" : figure.display_name;
    }
    function suggestedTitle(figure) {
        const first = root.dataset.name.trim().split(/\s+/)[0] || "My reflections";
        return (first+" and "+shortName(figure)).slice(0,200);
    }
    function portrait(container, id, name, ready) {
        container.replaceChildren();
        const placeholder = createNode("span","philosopher-initial",name.trim().split(/\s+/).map(word=>word[0]).slice(0,2).join("").toUpperCase());
        placeholder.setAttribute("aria-hidden","true");
        container.append(placeholder);
        if (!ready) return;
        const img = new Image();
        img.alt = "Artistic portrait of "+name;
        img.decoding = "async";
        img.loading = "lazy";
        img.addEventListener("load",()=>{if (img.parentElement===container) placeholder.remove();},{once:true});
        img.addEventListener("error",()=>img.remove(),{once:true});
        img.src=api+"/portraits/"+enc(id);
        container.append(img);
        // The placeholder must not compete for space while an image is loading.
        img.style.gridArea="1 / 1";
        placeholder.style.gridArea="1 / 1";
    }
    function renderCover(cover, book, title) {
        cover.classList.add("philosopher-cover");
        cover.replaceChildren();
        const face = createNode("div","philosopher-cover-face");
        const frame = createNode("div","philosopher-portrait");
        portrait(frame,book.philosopher_id,book.philosopher_name,book.portrait_ready===true);
        face.append(frame,createNode("div","philosopher-cover-name",title));
        cover.append(face);
    }
    async function loadBooks() {
        const result = await request(api+"/books");
        books = new Map(result.books.map(book=>[book.id,book]));
        paidEnabled=result.paid_enabled===true;
    }
    function getBook(id) { return books.get(id)||null; }
    function catalogRender() {
        const grid=$("philosopher-catalog");
        grid.replaceChildren();
        const query=$("philosopher-search").value.trim().toLowerCase();
        const matches=figures.filter(f=>f.display_name.toLowerCase().includes(query));
        if (!matches.length) {
            grid.append(createNode("p","legacy-muted",query ? "No matching saved philosopher. Select Find philosopher to check historical names." : "Find a historical philosopher by name."));
        }
        for (const figure of matches) {
            const card=createNode("button","philosopher-choice");
            card.type="button";
            card.dataset.figure=figure.id;
            card.classList.toggle("selected",selected?.id===figure.id);
            card.setAttribute("aria-pressed",String(selected?.id===figure.id));
            const image=createNode("div","philosopher-portrait");
            portrait(image,figure.id,figure.display_name,figure.portrait_ready);
            card.append(image,createNode("strong","",figure.display_name));
            card.addEventListener("click",()=>selectFigure(figure));
            grid.append(card);
        }
        if(suggestions.length) {
            grid.append(createNode("p","legacy-muted","Did you mean…"));
            for(const name of suggestions) {
                const button=createNode("button","legacy-button",name);
                button.type="button";
                button.addEventListener("click",()=>lookupName(name));
                grid.append(button);
            }
        }
    }
    function updateCoverPreview() {
        if (!selected) return;
        renderCover($("philosopher-cover-preview"),{
            philosopher_id:selected.id,philosopher_name:selected.display_name,portrait_ready:selected.portrait_ready
        },$("philosopher-title").value||suggestedTitle(selected));
    }
    function selectedMode(){
        return $("philosopher-create").querySelector('input[name="philosopher-mode"]:checked')?.value;
    }
    function updateMode() {
        const form=$("philosopher-create");
        const guided=form.querySelector('[value="guided"]');
        const conversational=form.querySelector('[value="conversational"]');
        // Selecting the journal mode and choosing the historical figure are
        // separate actions. Missing shared assets must be prepared first.
        const locked=creating||lookingUp||preparing;
        guided.disabled=!selected||locked;
        conversational.disabled=!paidEnabled||!selected?.conversational_ready||locked;
        if (guided.checked&&guided.disabled&&!conversational.disabled) conversational.checked=true;
        if (conversational.checked&&conversational.disabled&&!guided.disabled) guided.checked=true;
        const ready=Boolean(selected?.guided_ready&&selected?.portrait_ready);
        const prepare=$("philosopher-prepare");
        prepare.hidden=!selected||ready;
        prepare.disabled=locked||!canWrite||!selected;
        prepare.textContent=selected?"Prepare "+selected.display_name:"Prepare philosopher";
        $("philosopher-selected").textContent=selected?"Selected philosopher: "+selected.display_name:"Select a philosopher";
        $("philosopher-create-submit").disabled=locked||!canWrite||!ready||form.querySelector('input[name="philosopher-mode"]:checked')?.disabled!==false;
        $("philosopher-find").disabled=locked||!$("philosopher-search").value.trim();
        $("philosopher-search").disabled=locked;
        $("philosopher-change").hidden=!selected||!mobilePicker?.matches;
        $("philosopher-change").disabled=locked;
    }
    function selectFigure(figure) {
        if(creating||lookingUp||preparing)return;
        const title=$("philosopher-title");
        // New explicit choice, new suggested title. Custom names remain
        // editable after selection and never determine the philosopher.
        if(selected?.id!==figure.id||!title.value)title.value=suggestedTitle(figure);
        const previousScrollTop=picker.scrollTop;
        const changedFigure=selected?.id!==figure.id;
        suggestions=[];selected=figure;
        $("philosopher-create-status").textContent="";
        const grid=$("philosopher-catalog");
        grid.querySelectorAll(":scope > .legacy-muted, :scope > .legacy-button")
            .forEach(node=>node.remove());
        for(const card of grid.querySelectorAll(".philosopher-choice")) {
            const match=card.dataset.figure===selected.id;
            card.classList.toggle("selected",match);
            card.setAttribute("aria-pressed",String(match));
        }
        if(changedFigure)updateCoverPreview();
        updateMode();
        if(picker.scrollTop!==previousScrollTop)picker.scrollTop=previousScrollTop;
        if(mobilePicker?.matches) {
            pickerReturnTop=previousScrollTop;
            window.requestAnimationFrame(()=>{
                if(!picker.open||selected?.id!==figure.id||!mobilePicker.matches)return;
                const target=$("philosopher-selected");
                target.focus({preventScroll:true});
                const top=picker.scrollTop+target.getBoundingClientRect().top
                    -picker.getBoundingClientRect().top-picker.clientTop-12;
                scrollPicker(Math.max(0,top));
            });
        }
    }
    function clearSelection() {
        selected=null;suggestions=[];
        $("philosopher-title").value="";
        $("philosopher-cover-preview").replaceChildren();
        $("philosopher-create-status").textContent="";
        updateMode();
    }
    async function lookupName(name) {
        if(creating||lookingUp||preparing||!name.trim())return;
        clearSelection();lookingUp=true;
        $("philosopher-search").value=name;
        updateMode();catalogRender();
        $("philosopher-create-status").textContent="Checking historical catalog…";
        try {
            const result=await request(api+"/resolve",{name});
            if(result.figure) {
                const figure=result.figure;
                figures=figures.filter(f=>f.id!==figure.id);
                figures.push(figure);
                $("philosopher-search").value=figure.display_name;
                $("philosopher-create-status").textContent="Select the verified philosopher to continue.";
            } else {
                suggestions=result.suggestions||[];
                $("philosopher-create-status").textContent="Select the intended name. No AI generation has started.";
            }
        } catch(error) {
            $("philosopher-create-status").textContent=error.message;
        } finally {
            lookingUp=false;catalogRender();updateMode();
        }
    }
    async function prepareSelected() {
        if(creating||lookingUp||preparing||!selected||$("philosopher-prepare").disabled)return;
        const id=selected.id;
        const needed=[];
        if(!selected.guided_ready)needed.push("questions");
        if(!selected.portrait_ready)needed.push("portrait");
        if(!needed.length)return;
        if(!window.confirm("Prepare missing shared assets for "+selected.display_name+"? Existing assets are reused. New assets may make a one-time AI request; no automatic retries."))return;
        preparing=true;updateMode();
        try {
            for(const kind of needed) {
                $("philosopher-create-status").textContent=kind==="questions"?"Preparing the shared question bank…":"Preparing the shared portrait…";
                const result=await request(api+"/prepare",{philosopher_id:id,kind,confirmed:"true"});
                selected=result.figure;
                figures=figures.map(f=>f.id===id?selected:f);
                updateCoverPreview();
                if(result.status!=="available") {
                    throw new Error(result.status==="in_progress"?"Preparation is in progress. Reopen this picker to check later.":"This asset needs operator review. No automatic generation will be repeated.");
                }
            }
            $("philosopher-create-status").textContent="Shared assets ready. You can create your journal.";
        } catch(error) {
            $("philosopher-create-status").textContent=error.message;
        } finally {
            preparing=false;catalogRender();updateMode();
        }
    }
    $("philosopher-find").addEventListener("click",()=>lookupName($("philosopher-search").value.trim()));
    $("philosopher-search").addEventListener("keydown",e=>{
        if(e.key==="Enter"){e.preventDefault();lookupName($("philosopher-search").value.trim());}
    });
    $("philosopher-prepare").addEventListener("click",prepareSelected);
    $("philosopher-change").addEventListener("click",()=>{
        if(!selected||creating||lookingUp||preparing)return;
        const cards=$("philosopher-catalog").querySelectorAll(".philosopher-choice");
        const card=Array.from(cards).find(item=>item.dataset.figure===selected.id);
        card?.focus({preventScroll:true});
        scrollPicker(pickerReturnTop);
    });
    mobilePicker?.addEventListener?.("change",updateMode);
    async function showPicker() {
        if (!canWrite||preparing||creating||lookingUp) return;
        selected=null;figures=[];suggestions=[];createToken=token();
        $("philosopher-create").reset();
        $("philosopher-create-status").textContent="Loading the reviewed catalog…";
        $("philosopher-catalog").replaceChildren();
        $("philosopher-cover-preview").replaceChildren();
        $("philosopher-create-submit").disabled=true;
        $("philosopher-search").value="";
        lookingUp=true;updateMode();
        picker.showModal();
        try {
            const result=await request(api+"/catalog?language=en");
            figures=result.figures;paidEnabled=result.paid_enabled;
            $("philosopher-create-status").textContent="";
        } catch(e){$("philosopher-create-status").textContent=e.message;}
        finally {lookingUp=false;catalogRender();updateMode();}
    }
    $("philosopher-search").addEventListener("input",()=>{
        if(!creating&&!preparing&&!lookingUp){clearSelection();catalogRender();}
    });
    $("philosopher-title").addEventListener("input",()=>{
        // Avoid re-fetching the portrait for each letter typed.
        const name=$("philosopher-cover-preview").querySelector(".philosopher-cover-name");
        if (name) name.textContent=$("philosopher-title").value||suggestedTitle(selected);
    });
    $("philosopher-create").addEventListener("change",updateMode);
    $("philosopher-create").addEventListener("submit",async e=>{
        e.preventDefault();
        const button=$("philosopher-create-submit");
        if(button.disabled||!selected||creating||lookingUp||preparing||!selected.guided_ready||!selected.portrait_ready)return;
        creating=true;
        updateMode();
        try {
            const data=await request(api+"/books",{philosopher_id:selected.id,mode:selectedMode(),language:"en",title:$("philosopher-title").value,request_token:createToken});
            books.set(data.book.id,{...data.book,portrait_ready:selected.portrait_ready});
            picker.close();changed(data.book.id,true,true);
        } catch(error){$("philosopher-create-status").textContent=error.message;}
        finally{creating=false;updateMode();}
    });
    function chatMessage(text){$("philosopher-chat-status").textContent=text||"";}
    function lastTurn(){return snapshot?.turns.at(-1)||null;}
    function pendingJob(){return jobs.find(j=>["reserved","running"].includes(j.state));}
    function canSaveGuidedDraft() {
        if(opening())return canWrite&&threadMode==="guided";
        return Boolean(snapshot && snapshot.session.mode==="guided" &&
            snapshot.session.state==="open" && entryStatus!=="published" && canWrite &&
            !snapshot.questions_exhausted && !pendingJob() && lastTurn()?.role==="guide");
    }
    function updateFinishControl() {
        if(!snapshot&&!opening())return;
        const finish=$("philosopher-finish");
        const input=$("philosopher-answer");
        const guided=threadMode==="guided";
        const saved=entryStatus==="draft"&&snapshot?.turns.some(t=>t.role==="user");
        const unsaved=input.value.trim()&&(!input.readOnly||guided);
        finish.textContent="Save reflection";
        finish.hidden=(!opening()&&entryStatus==="published")||!canWrite;
        finish.disabled=busy||!$("philosopher-review").hidden||Boolean(pendingJob())||finish.hidden||
            !(saved||(guided&&unsaved&&canSaveGuidedDraft()));
    }
    $("philosopher-answer").addEventListener("input",updateFinishControl);

    // Both guided buttons use the exact same authorized, idempotent answer
    // endpoint. No provider call, privacy write or entry publication here.
    async function saveGuidedDraft(text) {
        if(opening())await acceptOpening();
        if(!canSaveGuidedDraft()) throw new Error("This question is no longer available. Refresh before saving.");
        const seq=lastTurn().sequence;
        if(!pendingReply||pendingReply.seq!==seq||pendingReply.text!==text||pendingReply.retry!==false) {
            pendingReply={seq,text,retry:false,requestToken:token()};
        }
        pendingReply.uncertain=true;
        const data=await request(api+"/entries/"+enc(snapshot.session.entry_id)+"/answer",{
            sequence:String(seq),text,request_token:pendingReply.requestToken
        });
        $("philosopher-answer").value="";
        pendingReply=null;
        applySnapshot(data);
        return data;
    }

    function renderThreadControls() {
        $("philosopher-thread-modes").hidden=!canWrite;
        const current=entryStatus!=="published"&&snapshot?snapshot.session.mode:threadMode;
        for(const mode of ["guided","conversational"]) {
            const button=$("philosopher-mode-"+mode);
            button.setAttribute("aria-pressed",String(current===mode));
            button.classList.toggle("legacy-button-primary",current===mode);
            button.disabled=busy||!threadReady||Boolean(pendingJob())||(!snapshot?false:entryStatus!=="published"&&snapshot.session.state!=="open")||
                (mode==="conversational"&&!paidEnabled)||!$("philosopher-review").hidden;
        }
        const start=$("philosopher-thread-continue");
        $("philosopher-thread-continue-wrap").hidden=!canWrite||Boolean(opening()||(snapshot&&entryStatus!=="published"));
        start.textContent=snapshot?"Continue conversation":"Start conversation";
        start.disabled=busy||!threadReady||(threadMode==="conversational"&&!paidEnabled);
    }
    function renderTurns(preserveScroll=false) {
        const grid=$("philosopher-turns"),oldHeight=grid.scrollHeight,oldTop=grid.scrollTop;
        grid.replaceChildren();
        if(threadBefore) {
            const older=createNode("button","legacy-button","Load earlier messages");
            older.type="button";older.disabled=busy;
            older.addEventListener("click",loadEarlier);
            grid.append(older);
        }
        const turns=[...threadHistory,...(snapshot?.turns||[])];
        if(opening()?.content)turns.push(opening());
        let previous=null;
        for (const turn of turns) {
            const entry=turn.entry_id||snapshot?.session.entry_id||"";
            if(previous?.entry!==entry&&turn.role==="guide"&&previous?.role==="guide"&&
                turn.question_id&&previous.question_id===turn.question_id&&previous.content===turn.content) {
                previous={...turn,entry};continue;
            }
            previous={...turn,entry};
            const card=createNode("div","philosopher-turn "+(turn.role==="user"?"user":"guide"));
            card.dataset.entryId=turn.entry_id||snapshot?.session.entry_id||"";
            card.append(createNode("strong","",turn.role==="user"?"You":activeBook.philosopher_name),createNode("p","",turn.content));
            grid.append(card);
        }
        if (!turns.length) grid.append(createNode("p","legacy-muted","Begin with what is on your mind."));
        if(preserveScroll) grid.scrollTop=oldTop+grid.scrollHeight-oldHeight;
        else grid.scrollTop=grid.scrollHeight;
    }
    function renderSession() {
        if (!activeBook) return;
        renderThreadControls();
        if (!snapshot&&!opening()) {
            renderTurns();
            $("philosopher-reply").hidden=true;
            $("philosopher-review").hidden=true;
            $("philosopher-refresh").hidden=threadReady;
            $("philosopher-refresh").disabled=busy;
            $("philosopher-credits").textContent="";
            $("philosopher-session-mode").textContent=modeName(threadMode);
            return;
        }
        const preview=opening();
        const isPaid=threadMode==="conversational";
        const open=canWrite&&(Boolean(preview)||(snapshot.session.state==="open"&&entryStatus!=="published"));
        const last=preview?null:lastTurn();
        const unresolved=Boolean(pendingJob());
        const retry=isPaid&&last?.role==="user"&&(!last.mode||last.mode==="conversational")&&!unresolved;
        renderTurns();
        const published=entryStatus==="published"&&!preview;
        const input=$("philosopher-answer"),send=$("philosopher-send");
        $("philosopher-session-mode").textContent=modeName(threadMode)+(published?" · Reflection saved":"");
        $("philosopher-guide-note").textContent=isPaid?"AI-inspired conversation, not historical quotations.":"Reviewed reflective prompts";
        $("philosopher-refresh").hidden=published||Boolean(preview&&!isPaid);
        if(published) {
            // Read the exact stored turns without a composer, credit lookup,
            // retry, or the human-only publication review.
            input.value="";
            input.disabled=true;
            send.disabled=true;
            $("philosopher-reply").hidden=true;
            $("philosopher-review").hidden=true;
            $("philosopher-credits").textContent="";
            updateFinishControl();
            chatMessage("");
            return;
        }
        if ($("philosopher-review").hidden) $("philosopher-reply").hidden=false;
        input.dataset.dictationContext=preview?"opening-"+activeBook.id:snapshot.session.entry_id;
        input.maxLength=isPaid?6000:12000;
        if (retry) input.value=last.content;
        input.readOnly=retry||(!isPaid&&Boolean(pendingReply?.uncertain));
        const canSend=open&&(!snapshot?.questions_exhausted||Boolean(preview))&&!unresolved&&(!isPaid||(paidEnabled&&balance>0));
        input.disabled=busy||!canSend;
        send.disabled=busy||!canSend;
        $("philosopher-credits").textContent=isPaid?(balance===null?"Credit balance unavailable":balance+" reply credits"):"Free guided reflection";
        send.textContent=isPaid?(retry?"Retry reply · 1 credit":"Reply · 1 credit"):"Save & continue";
        updateFinishControl();
        $("philosopher-refresh").disabled=busy;
        if (unresolved) chatMessage("A reply is still pending. Refresh to check its status; no new credits will be charged.");
        else if (!preview&&snapshot.questions_exhausted) chatMessage("You've reached the end of the available questions. Finish your entry.");
        else if (!preview&&snapshot.session.state==="sealed"&&entryStatus!=="published") chatMessage("Your reflection is ready to save.");
    }
    function applySnapshot(data) {
        snapshot=data.conversation;entryStatus=data.entry_status||entryStatus||"draft";
        if(entryStatus!=="published") threadMode=snapshot.session.mode;
        if(snapshot.session.mode==="guided"&&pendingReply&&
            snapshot.turns.some(t=>t.role==="user"&&t.sequence===pendingReply.seq+1&&t.content===pendingReply.text)) {
            if($("philosopher-answer").value.trim()===pendingReply.text)$("philosopher-answer").value="";
            pendingReply=null;
        }
        jobs=data.paid_requests||jobs;
        if(data.credits) balance=data.credits.remaining_turns;
        if(data.job) {
            jobs=jobs.filter(j=>j.id!==data.job.id);
            jobs.push(data.job);
        }
        renderSession();
    }
    function showSession(book) {
        activeBook=book; snapshot=null;jobs=[];balance=null;entryStatus="draft";pendingReply=null;
        threadReady=false;threadMode=book.mode;threadHistory=[];threadBefore=null;openings={};
        $("philosopher-thread-modes").hidden=true;
        $("philosopher-thread-continue-wrap").hidden=true;
        $("philosopher-session-title").textContent=book.title;
        $("philosopher-session-mode").textContent=modeName(book.mode);
        $("philosopher-guide-name").textContent=book.philosopher_name;
        $("philosopher-guide-note").textContent=book.mode==="guided"?"Reviewed reflective prompts":"AI-inspired conversation, not historical quotations.";
        const mob=$("philosopher-mobile-guide");
        mob.replaceChildren();
        const small=createNode("div","philosopher-portrait");
        portrait(small,book.philosopher_id,book.philosopher_name,book.portrait_ready);
        mob.append(small,createNode("span","",book.philosopher_name));
        portrait($("philosopher-guide-portrait"),book.philosopher_id,book.philosopher_name,book.portrait_ready);
        $("philosopher-answer").value="";
        delete $("philosopher-answer").dataset.dictationContext;
        $("philosopher-turns").replaceChildren();
        $("philosopher-review").hidden=true;
        $("philosopher-reply").hidden=false;
        $("philosopher-send").disabled=true;$("philosopher-finish").disabled=true;
        $("philosopher-refresh").disabled=true;
        $("philosopher-refresh").hidden=false;
        $("philosopher-answer").disabled=true;
        $("philosopher-credits").textContent="";
        chatMessage("Loading your reflection…");
        session.showModal();
    }
    async function refreshSession() {
        if(opening()) {
            if(threadMode==="conversational") balance=(await request(api+"/credits")).credits.remaining_turns;
            return;
        }
        if(!snapshot) return;
        const id=snapshot.session.entry_id;
        const result=await request(api+"/entries/"+enc(id));
        if(result.entry_status!=="published"&&result.conversation.session.mode==="conversational") {
            const c=await request(api+"/credits");balance=c.credits.remaining_turns;
        }
        applySnapshot(result);
        if(snapshot.session.mode==="guided"&&pendingReply&&lastTurn()?.sequence===pendingReply.seq) {
            pendingReply.uncertain=false;
        }
    }
    async function loadThread(ask=false) {
        const result=await request(api+"/books/"+enc(activeBook.id)+"/thread"+(ask&&canWrite?"?opening=1":""));
        threadReady=true;threadHistory=result.history.turns;threadBefore=result.history.before;
        threadMode=result.mode;snapshot=null;entryStatus=result.entry_status;jobs=result.paid_requests||[];balance=null;
        openings=ask&&canWrite&&!pendingJob()?result.openings||{}:{};
        if(result.conversation)applySnapshot(result);
        else renderSession();
        if(threadMode==="conversational"&&(opening()||(snapshot&&entryStatus!=="published")))
            balance=(await request(api+"/credits")).credits.remaining_turns;
        renderSession();
    }
    async function openThread(book,focusEntry=null) {
        if(busy||session.open)return;
        askOnOpen=!focusEntry;
        entryTokens.delete(book.id);
        showSession(book);busy=true;
        try {
            await loadThread(askOnOpen);
            chatMessage("");
        } catch(error){chatMessage(error.message);}
        finally {
            busy=false;renderSession();
            if(focusEntry) {
                const target=Array.from($("philosopher-turns").children).find(el=>el.dataset.entryId===focusEntry);
                target?.scrollIntoView({block:"center"});
            }
        }
    }
    async function loadEarlier() {
        if(busy||!threadBefore||!snapshot)return;
        busy=true;
        try {
            const params=new URLSearchParams({focus:snapshot.session.entry_id,before_entry:threadBefore.entry_id,before_sequence:String(threadBefore.sequence)});
            const result=await request(api+"/books/"+enc(activeBook.id)+"/thread?"+params);
            threadHistory=[...result.history.turns,...threadHistory];
            threadBefore=result.history.before;
            chatMessage("");
        }catch(error){chatMessage(error.message);}
        finally{busy=false;renderThreadControls();renderTurns(true);}
    }
    async function startThread(fields={}) {
        if(!entryTokens.has(activeBook.id))entryTokens.set(activeBook.id,token());
        return request(api+"/books/"+enc(activeBook.id)+"/entries",{
            thread:"true",mode:threadMode,request_token:entryTokens.get(activeBook.id),...fields
        });
    }
    // Opening a book is read-only. Commit the displayed prompt only when the
    // writer submits, then use the original answer or confirmed reply endpoint.
    async function acceptOpening() {
        const prompt=opening(),previous=snapshot?.session.entry_id||"";
        const draft=entryStatus==="draft",sequence=draft?lastTurn()?.sequence||0:0;
        const data=await startThread({opening_from:previous,opening_id:prompt.question_id||"",
            ...(draft?{sequence:String(sequence)}:{})});
        const {session:next,turns}=data.conversation,last=turns.at(-1);
        const matches=prompt.question_id
            ? last?.sequence===sequence+1&&last.question_id===prompt.question_id&&
              last.role==="guide"&&(prompt.resume||last.content===prompt.content)
            : prompt.resume&&!turns.length;
        if(!matches||next.mode!==threadMode||next.state!=="open"||(draft&&next.entry_id!==previous))
            throw new Error("The conversation changed. Reopen the journal before replying.");
        if(entryStatus==="published")
            threadHistory.push(...snapshot.turns.map(t=>({...t,entry_id:previous})));
        entryTokens.delete(activeBook.id);
        openings={};entryStatus="draft";jobs=[];
        applySnapshot(data);
    }
    $("philosopher-thread-continue").addEventListener("click",async()=>{
        if(!threadReady||busy||!canWrite||(snapshot&&entryStatus!=="published"))return;
        busy=true;renderThreadControls();
        try {
            await startThread();
            await loadThread();
            entryTokens.delete(activeBook.id);
            chatMessage("");
        }catch(error){chatMessage(error.message);}
        finally{busy=false;renderSession();}
    });
    async function selectThreadMode(mode) {
        if(!threadReady||busy||!canWrite||mode===threadMode||Boolean(pendingJob()))return;
        if(mode==="conversational"&&!paidEnabled)return;
        if(opening()&&$("philosopher-answer").value.trim()){
            chatMessage("Send or clear your reflection before switching modes.");return;
        }
        if(!snapshot||entryStatus==="published"){
            threadMode=mode;balance=null;busy=true;renderSession();chatMessage("");
            try {
                if(opening()&&mode==="conversational")balance=(await request(api+"/credits")).credits.remaining_turns;
            }catch(error){chatMessage(error.message);}
            finally{busy=false;renderSession();}
            return;
        }
        if(snapshot.session.state!=="open"||!$("philosopher-review").hidden)return;
        if(pendingReply?.uncertain){chatMessage("Refresh to verify the last response before switching.");return;}
        const input=$("philosopher-answer");
        const wasRetry=input.readOnly;
        busy=true;renderSession();
        try {
            const result=await request(api+"/entries/"+enc(snapshot.session.entry_id)+"/mode",{mode,sequence:String(lastTurn()?.sequence||0)});
            openings={};
            if(wasRetry)input.value="";
            pendingReply=null;balance=null;
            applySnapshot(result);
            if(mode==="conversational")balance=(await request(api+"/credits")).credits.remaining_turns;
            chatMessage("");
        }catch(error){chatMessage(error.message);}
        finally{busy=false;renderSession();}
    }
    $("philosopher-mode-guided").addEventListener("click",()=>selectThreadMode("guided"));
    $("philosopher-mode-conversational").addEventListener("click",()=>selectThreadMode("conversational"));
    $("philosopher-refresh").addEventListener("click",async()=>{
        if(busy)return;
        busy=true;renderSession();chatMessage("");
        try{if(!threadReady)await loadThread(askOnOpen);else await refreshSession();}catch(e){chatMessage(e.message);}
        finally{busy=false;renderSession();}
    });
    $("philosopher-reply").addEventListener("submit",async e=>{
        e.preventDefault();
        if(busy||(!snapshot&&!opening())||$("philosopher-send").disabled)return;
        const isPaid=threadMode==="conversational",last=opening()?null:lastTurn();
        const text=$("philosopher-answer").value.trim();
        if(!text)return;
        if(!isPaid) {
            busy=true;renderSession();chatMessage("Saving your reflection…");
            try {await saveGuidedDraft(text);chatMessage("");}
            catch(error) {chatMessage(error.message+(opening()?"":" Refresh to verify the conversation before retrying."));}
            finally {busy=false;renderSession();}
            return;
        }
        const retry=last?.role==="user"&&(!last.mode||last.mode==="conversational");
        if(!window.confirm(retry?"Retry this reply for one credit?":"Generate a reply with one credit?"))return;
        busy=true;renderSession();chatMessage("Generating your reply…");
        try {
            if(opening())await acceptOpening();
            const seq=lastTurn()?.sequence||0;
            if(!pendingReply||pendingReply.seq!==seq||pendingReply.text!==text||pendingReply.retry!==retry) {
                pendingReply={seq,text,retry,requestToken:token()};
            }
            const body={sequence:String(seq),text,request_token:pendingReply.requestToken,confirmed:"true",retry_failed:String(retry)};
            const data=await request(api+"/entries/"+enc(snapshot.session.entry_id)+"/reply",body);
            $("philosopher-answer").value="";
            pendingReply=null;
            chatMessage("");
            applySnapshot(data);
            if(data.job&&!["completed","succeeded"].includes(data.job.state)&&["failed","discarded","cancelled"].includes(data.job.state)) {
                chatMessage("The reply was not delivered. Your reflection is preserved. Retry only if you choose to spend another credit.");
            }
        } catch(error) {
            // Never repeat a paid request automatically. Refresh before a
            // deliberate retry, retaining the same idempotency token if needed.
            chatMessage(error.message+(opening()?"":" Refresh to verify the conversation before retrying."));
            if(!opening())balance=null;
        } finally {busy=false;renderSession();}
    });
    let originalPreference="inherit";
    $("philosopher-finish").addEventListener("click",async()=>{
        if(busy||(!snapshot&&!opening())||$("philosopher-finish").disabled)return;
        const input=$("philosopher-answer");
        const text=input.readOnly&&threadMode!=="guided"?"":input.value.trim();
        if(text&&threadMode!=="guided") {
            chatMessage("Send your unsaved reflection before finishing.");return;
        }
        if(text&&!canSaveGuidedDraft()) {
            chatMessage("Refresh to verify your current question before saving.");return;
        }
        busy=true;renderSession();chatMessage(text?"Saving your final reflection…":"");
        try {
            if(text)await saveGuidedDraft(text);
            const id=enc(snapshot.session.entry_id);
            const [preview, entry]=await Promise.all([request(api+"/entries/"+id+"/journal-preview"),request(original+"/entries/"+id)]);
            $("philosopher-human-text").textContent=preview.content;
            $("philosopher-entry-title").value=entry.entry.title||new Date().toLocaleDateString(undefined,{year:"numeric",month:"long",day:"numeric"});
            originalPreference=entry.entry.ai_preference||"inherit";
            $("philosopher-entry-privacy").value=originalPreference;
            $("philosopher-review").hidden=false;$("philosopher-reply").hidden=true;
            chatMessage("");
            $("philosopher-review").scrollIntoView({block:"nearest"});
        } catch(error){chatMessage(error.message+(pendingReply&&snapshot.session.mode==="guided"?" Your text is preserved. Refresh to verify the save before retrying.":""));}
        finally{busy=false;renderSession();}
    });
    $("philosopher-review-back").addEventListener("click",()=>{
        $("philosopher-review").hidden=true;$("philosopher-reply").hidden=false;
        updateFinishControl();
    });
    $("philosopher-review").addEventListener("submit",async e=>{
        e.preventDefault();if(busy||!snapshot)return;
        busy=true;$("philosopher-publish").disabled=true;chatMessage("Saving your journal…");
        try {
            const id=enc(snapshot.session.entry_id);
            const result=await request(api+"/entries/"+id+"/finish",{});
            if(!result.already_published) {
                if(result.existing_draft) throw new Error("An edited journal draft already exists. Your writing was not overwritten.");
                const expected=original+"/entries/"+id+"/save";
                if(result.save_url!==expected)throw new Error("Unexpected journal save path.");
                const preference=$("philosopher-entry-privacy").value;
                if(preference!==originalPreference){
                    await request(original+"/entries/"+id+"/privacy",{ai_preference:preference});
                    originalPreference=preference;
                }
                await request(result.save_url,{title:$("philosopher-entry-title").value,content:result.content,publish:"true"});
            }
            openings={};entryStatus="published";
            $("philosopher-review").hidden=true;
            $("philosopher-answer").value="";
            pendingReply=null;
            chatMessage("");
        } catch(error){chatMessage(error.message);}
        finally{busy=false;$("philosopher-publish").disabled=false;renderSession();}
    });
    function openRename(book) {
        if(!canWrite)return;
        renameBook=book;
        $("philosopher-new-title").value=book.title;
        $("philosopher-rename-status").textContent="";
        rename.showModal();
    }
    $("philosopher-rename-form").addEventListener("submit",async e=>{
        e.preventDefault();
        const button=e.currentTarget.querySelector('[type="submit"]');
        if(button.disabled||!renameBook)return;
        button.disabled=true;
        try{
            const data=await request(api+"/books/"+enc(renameBook.id)+"/rename",{title:$("philosopher-new-title").value});
            books.set(renameBook.id,{...renameBook,...data.book});
            rename.close();changed(data.book.id,true);
        } catch(error){$("philosopher-rename-status").textContent=error.message;}
        finally{button.disabled=false;}
    });
    function closeSession(event){
        if(busy){event?.preventDefault();return;}
        const input=$("philosopher-answer");
        if(input.value.trim()&&(!input.readOnly||snapshot?.session.mode==="guided")&&!window.confirm("Close without sending this reflection?")){
            event?.preventDefault();return;
        }
        if(event?.type!=="cancel")session.close();
    }
    for(const el of document.querySelectorAll("button[data-close]")){
        el.addEventListener("click",()=>{
            if(el.dataset.close==="session")closeSession();
            else if(el.dataset.close==="picker"){if(!creating&&!preparing&&!lookingUp)picker.close();}
            else rename.close();
        });
    }
    picker.addEventListener("cancel",e=>{if(creating||preparing||lookingUp)e.preventDefault();});
    session.addEventListener("cancel",closeSession);
    session.addEventListener("close",()=>{
        if(activeBook)changed(activeBook.id,false);
    });
    // Only the existing Journal page uses this adapter. No global polling.
    window.LegacyPhilosopherJournals={loadBooks,getBook,renderCover,showPicker,openThread,openRename};
})();
