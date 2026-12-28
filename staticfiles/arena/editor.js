(() => {
  const get = id => document.getElementById(id);
  const lang = get('lang'), source = get('source'), output = get('console-output');
  const run = get('run'), submit = get('submit'), reset = get('reset-code');
  const routes = JSON.parse(get('routing').textContent);
  const starters = JSON.parse(get('starters').textContent);
  const modes = {python:'python',cpp:'text/x-c++src',c:'text/x-csrc',java:'text/x-java',csharp:'text/x-csharp',scala:'text/x-scala'};
  const editor = window.CodeMirror?.fromTextArea(source, {
    lineNumbers:true,indentUnit:4,tabSize:4,screenReaderLabel:'Source code',
    extraKeys:{Tab:cm => cm.somethingSelected() ? cm.indentSelection('add') : cm.replaceSelection('    ')}
  });
  editor?.setSize('100%',342);

  // Full-screen dark mode toggle
  const themeBtn = get('theme-toggle');
  const applyTheme = dark => {
    document.documentElement.classList.toggle('arena-dark-root', dark);
    document.body.classList.toggle('arena-dark', dark);
    if (themeBtn) {
      themeBtn.setAttribute('aria-pressed', String(dark));
      const label = get('theme-toggle-label');
      const icon = themeBtn.querySelector('i');
      if (label) label.textContent = dark ? 'Light mode' : 'Dark mode';
      if (icon) icon.className = dark ? 'bi bi-sun' : 'bi bi-moon-stars';
    }
    editor?.refresh();
  };
  let initialDark = false;
  try { initialDark = localStorage.getItem('arena:theme') === 'dark'; } catch {}
  applyTheme(initialDark);
  themeBtn?.addEventListener('click', () => {
    const next = !document.body.classList.contains('arena-dark');
    try { localStorage.setItem('arena:theme', next ? 'dark' : 'light'); } catch {}
    applyTheme(next);
  });

  // Enable Bootstrap tooltips for hidden-language compiler notice
  if (window.bootstrap?.Tooltip) {
    for (const tip of document.querySelectorAll('[data-bs-toggle="tooltip"]')) {
      new window.bootstrap.Tooltip(tip);
    }
  }

  // Internal copy-paste enforcement (blocks external clipboard text & external drops)
  const arenaHead = document.querySelector('.arena-head');
  const contestId = arenaHead?.dataset.contestId || '0';
  const userId = arenaHead?.dataset.userId || 'anon';
  const clipKey = 'arena:internalClipVariants:' + contestId + ':' + userId;
  const pasteBanner = get('paste-warning');
  const normalizeClip = text => String(text ?? '').replace(/\r\n?/g, '\n');
  let internalClipVariants = [];
  try {
    const stored = JSON.parse(sessionStorage.getItem(clipKey) || '[]');
    if (Array.isArray(stored)) internalClipVariants = stored;
  } catch {}
  let pasteTimer = null;

  const hidePasteWarning = () => {
    if (pasteTimer) { clearTimeout(pasteTimer); pasteTimer = null; }
    if (pasteBanner) pasteBanner.hidden = true;
  };
  const showPasteWarning = message => {
    if (!pasteBanner) return;
    const textEl = get('paste-warning-text');
    if (textEl && message) textEl.textContent = message;
    pasteBanner.hidden = false;
    if (pasteTimer) clearTimeout(pasteTimer);
    pasteTimer = setTimeout(hidePasteWarning, 6000);
  };
  get('dismiss-paste-warning')?.addEventListener('click', hidePasteWarning);

  const recordInternalClipVariants = variants => {
    const cleaned = variants.map(normalizeClip).filter(Boolean);
    if (!cleaned.length) return;
    internalClipVariants = [...new Set(cleaned)];
    try { sessionStorage.setItem(clipKey, JSON.stringify(internalClipVariants)); } catch {}
  };
  const captureEditorSelectionClip = () => {
    if (!editor) {
      const sel = source.value.slice(source.selectionStart, source.selectionEnd);
      recordInternalClipVariants([sel]);
      return;
    }
    if (editor.somethingSelected()) {
      recordInternalClipVariants([editor.getSelections().join('\n')]);
      return;
    }
    // CodeMirror lineWiseCopyCut copies the current line when nothing is selected.
    const lineText = editor.getLine(editor.getCursor().line) ?? '';
    recordInternalClipVariants([lineText, lineText + '\n']);
  };
  const isAllowedClip = text => {
    const normalized = normalizeClip(text);
    if (!normalized) return true;
    let saved = internalClipVariants;
    if (!saved.length) {
      try {
        const parsed = JSON.parse(sessionStorage.getItem(clipKey) || '[]');
        if (Array.isArray(parsed)) saved = parsed;
      } catch {}
    }
    return saved.includes(normalized);
  };

  const editorTarget = editor ? editor.getWrapperElement() : source;
  let internalDrag = false;

  editorTarget?.addEventListener('copy', captureEditorSelectionClip, true);
  editorTarget?.addEventListener('cut', captureEditorSelectionClip, true);
  editorTarget?.addEventListener('dragstart', () => { internalDrag = true; }, true);
  document.addEventListener('dragend', () => { internalDrag = false; }, true);

  editorTarget?.addEventListener('paste', e => {
    const clipText = e.clipboardData?.getData('text/plain');
    if (clipText !== undefined && !isAllowedClip(clipText)) {
      e.preventDefault();
      e.stopPropagation();
      showPasteWarning('This cannot be pasted from an external source. Only code copied within this editor is allowed.');
      return;
    }
    hidePasteWarning();
  }, true);

  editorTarget?.addEventListener('drop', e => {
    if (internalDrag) { internalDrag = false; return; }
    const droppedText = e.dataTransfer?.getData('text/plain');
    if (droppedText !== undefined && !isAllowedClip(droppedText)) {
      e.preventDefault();
      e.stopPropagation();
      showPasteWarning('External text cannot be dropped into the editor. Only code copied within this editor is allowed.');
    }
  }, true);

  if (editor) {
    editor.on('beforeChange', (_cm, change) => {
      if (change.origin === 'paste') {
        const pastedText = change.text.join('\n');
        if (!isAllowedClip(pastedText)) {
          change.cancel();
          showPasteWarning('This cannot be pasted from an external source. Only code copied within this editor is allowed.');
        } else {
          hidePasteWarning();
        }
      }
    });
  }

  // Tab-switch & focus-loss warning tracker (3 warnings + exceeded state)
  const MAX_TAB_WARNINGS = 3;
  const tabKey = 'arena:tabswitches:' + contestId + ':' + userId;
  const tabModalEl = get('tabWarningModal');
  const tabPill = get('tab-warning-pill');
  const tabCountPill = get('tab-switch-count-pill');
  let tabSwitches = 0;
  try { tabSwitches = Math.max(0, parseInt(sessionStorage.getItem(tabKey) || '0', 10) || 0); } catch {}
  let tabModal = null;
  if (tabModalEl && window.bootstrap?.Modal) {
    tabModal = new window.bootstrap.Modal(tabModalEl);
    tabModalEl.addEventListener('hidden.bs.modal', () => editor?.focus());
  }

  const renderTabBadge = () => {
    if (tabCountPill) tabCountPill.textContent = String(tabSwitches);
    if (tabPill) {
      tabPill.classList.toggle('is-warn', tabSwitches > 0 && tabSwitches <= MAX_TAB_WARNINGS);
      tabPill.classList.toggle('is-danger', tabSwitches > MAX_TAB_WARNINGS);
    }
  };
  renderTabBadge();

  const updateTabModalContent = count => {
    const titleEl = get('tabWarningTitle');
    const badgeEl = get('tab-warning-count-badge');
    const msgEl = get('tab-warning-message');
    if (count <= MAX_TAB_WARNINGS) {
      if (titleEl) titleEl.innerHTML = '<i class="bi bi-exclamation-triangle-fill me-2" aria-hidden="true"></i>Tab Switch Warning';
      if (badgeEl) badgeEl.textContent = 'Tab Switches: ' + count + ' / ' + MAX_TAB_WARNINGS;
      if (msgEl) {
        msgEl.textContent = 'Warning ' + count + ' of ' + MAX_TAB_WARNINGS +
          ': Switching tabs or leaving the coding window is not permitted during this contest. Please stay on this tab.';
      }
    } else {
      if (titleEl) titleEl.innerHTML = '<i class="bi bi-shield-x me-2" aria-hidden="true"></i>Tab Switch Limit Exceeded';
      if (badgeEl) badgeEl.textContent = 'Limit Exceeded: ' + count + ' / ' + MAX_TAB_WARNINGS;
      if (msgEl) {
        msgEl.textContent = 'You have exceeded the maximum limit of ' + MAX_TAB_WARNINGS +
          ' tab-switch warnings (total switches: ' + count + '). Please remain on this contest tab.';
      }
    }
  };

  let isNavigating = false;
  let suppressBlur = false;
  let lastSwitchAt = 0;
  let blurCheckTimer = null;
  document.addEventListener('click', e => {
    const link = e.target?.closest?.('a[href]');
    if (link && link.target !== '_blank' && !e.ctrlKey && !e.metaKey && !e.shiftKey) isNavigating = true;
  }, true);
  window.addEventListener('pagehide', () => { isNavigating = true; });
  window.addEventListener('beforeunload', () => { isNavigating = true; });

  const recordTabSwitch = () => {
    if (ended || isNavigating || suppressBlur) return;
    const now = Date.now();
    if (now - lastSwitchAt < 900) return;
    lastSwitchAt = now;
    tabSwitches += 1;
    try { sessionStorage.setItem(tabKey, String(tabSwitches)); } catch {}
    renderTabBadge();
    updateTabModalContent(tabSwitches);
    if (tabModal) {
      tabModal.show();
    } else if (tabModalEl) {
      tabModalEl.classList.add('show');
    }
  };

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) recordTabSwitch();
  });
  window.addEventListener('blur', () => {
    if (blurCheckTimer) clearTimeout(blurCheckTimer);
    blurCheckTimer = setTimeout(() => {
      if (suppressBlur) return;
      if (document.activeElement && document.activeElement.tagName === 'SELECT') return;
      if (document.hidden || !document.hasFocus()) recordTabSwitch();
    }, 180);
  });
  window.addEventListener('focus', () => {
    if (blurCheckTimer) { clearTimeout(blurCheckTimer); blurCheckTimer = null; }
  });
  const read = () => editor ? editor.getValue() : source.value;
  const drafts = {};
  let key, busy = false, ended = false, retryKey = null, dirtySinceSubmit = false;
  const problemStatuses = JSON.parse(get('problem-statuses')?.textContent || '[]');
  const finishModalEl = get('finishContestModal');
  const currentProblemId = Number(finishModalEl?.dataset.currentProblem || 0);

  function save(){
    drafts[key] = read();
    try { sessionStorage.setItem(key, drafts[key]); get('draft').textContent = 'Auto-saved in browser'; }
    catch { get('draft').textContent='Saved in session memory'; }
    retryKey = null;
  }
  function controls(){
    const [samples,grading] = routes[lang.value] || ['unavailable','unavailable'];
    lang.disabled = reset.disabled = busy;
    run.disabled = busy || ended || samples === 'unavailable';
    submit.disabled = busy || ended || grading === 'unavailable';
    let note = '';
    if (samples==='wandbox' || grading==='preview')
      note += 'Wandbox evaluates your code on public sample inputs only. Do not paste confidential code. ';
    if (lang.value==='java' && samples==='wandbox') note += 'Name the entry class Main without the public modifier for Wandbox. ';
    if (grading==='local') note += 'Python compiler ready · Submit Code evaluates all test cases and saves your score.';
    if (grading==='judge0') note += (samples==='judge0' ? 'Compile and Run and Submit Code evaluate via' : 'Submit Code evaluates via') + ' the configured judge server.';
    if (grading==='unavailable') note += 'Compiler grading for this language requires Judge0 server configuration.';
    get('engine-note').textContent=ended ? 'This contest has ended.' : note;
  }
  function loadCode(initial){
    source.value = initial;
    editor?.setOption('mode',modes[lang.value] || 'text/plain');
    editor?.setValue(initial);
    editor?.clearHistory();
    save();
  }
  lang.onchange=()=>{
    key = source.dataset.prefix+lang.value;
    let saved;
    try { saved=sessionStorage.getItem(key); } catch {}
    loadCode(drafts[key] ?? saved ?? starters[lang.value] ?? '');
    controls();
  };
  lang.onchange();
  if(editor) {
    editor.on('change', (_cm, change) => {
      save();
      if (change?.origin !== 'setValue') dirtySinceSubmit = true;
    });
  } else {
    source.oninput = () => { save(); dirtySinceSubmit = true; };
  }
  if (finishModalEl) {
    const renderFinishSummary = () => {
      const list = get('finish-problem-list');
      const unsavedNote = get('finish-unsaved-note');
      const errEl = get('finish-error');
      if (errEl) { errEl.hidden = true; errEl.textContent = ''; }
      if (unsavedNote) unsavedNote.hidden = !dirtySinceSubmit;
      if (list) {
        list.replaceChildren();
        for (const p of problemStatuses) {
          const item = document.createElement('li');
          item.className = 'list-group-item d-flex justify-content-between align-items-center gap-2';
          const titleSpan = document.createElement('span');
          titleSpan.textContent = p.order + ' · ' + p.title;
          const badge = document.createElement('span');
          if (!p.submitted) {
            badge.className = 'badge text-bg-warning';
            badge.textContent = 'Not submitted';
          } else if (p.status === 'ACCEPTED') {
            badge.className = 'badge text-bg-success';
            badge.textContent = 'Accepted · ' + p.score + '/' + p.max_score + ' pts';
          } else {
            badge.className = 'badge text-bg-secondary';
            badge.textContent = (p.status_label || pretty(p.status)) + ' · ' + p.score + '/' + p.max_score + ' pts';
          }
          item.append(titleSpan, badge);
          list.appendChild(item);
        }
      }
    };
    finishModalEl.addEventListener('show.bs.modal', renderFinishSummary);
    const confirmFinishBtn = get('confirm-finish-contest');
    const cancelFinishBtn = get('cancel-finish-contest');
    confirmFinishBtn?.addEventListener('click', async () => {
      const errEl = get('finish-error');
      confirmFinishBtn.disabled = true;
      if (cancelFinishBtn) cancelFinishBtn.disabled = true;
      confirmFinishBtn.textContent = 'Submitting Contest…';
      if (errEl) { errEl.hidden = true; errEl.textContent = ''; }
      isNavigating = true;
      ended = true;
      controls();
      try {
        const res = await fetch(finishModalEl.dataset.finishUrl, {
          method: 'POST',
          headers: { 'X-CSRFToken': document.querySelector('[name=csrfmiddlewaretoken]').value },
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || 'Could not submit contest.');
        window.location.href = data.redirect_url;
      } catch (err) {
        isNavigating = false;
        ended = false;
        controls();
        confirmFinishBtn.disabled = false;
        if (cancelFinishBtn) cancelFinishBtn.disabled = false;
        confirmFinishBtn.textContent = 'Submit Contest';
        if (errEl) {
          errEl.textContent = err?.message || 'Unable to finish contest right now. Please try again.';
          errEl.hidden = false;
        }
      }
    });
  }
  reset.onclick=()=>{
    suppressBlur = true;
    const confirmed = confirm('Reset editor to the starter code? Your current draft will be replaced.');
    setTimeout(() => { suppressBlur = false; }, 150);
    if (confirmed) loadCode(starters[lang.value] || '');
  };
  const clock = get('countdown');
  if(clock){
    const update=()=>{
      const remaining=Math.max(0,Math.ceil((Date.parse(clock.dataset.end)-Date.now())/1000));
      const format=n=>String(n).padStart(2,'0');
      clock.textContent=remaining ? [Math.floor(remaining/3600),Math.floor(remaining/60)%60,remaining%60].map(format).join(':')+' left' : 'Ended';
      if(!remaining){ended=true;controls();}
    };
    update();setInterval(update,1000);
  }
  function show(title, text, kind=''){
    get('result-heading').textContent=title;
    get('response-box').className='verdict '+kind;
    output.textContent=text;
  }
  const pretty = value => value.replaceAll('_',' ').toLowerCase().replace(/^./,c=>c.toUpperCase());
  for(const button of [run,submit]) button.onclick=async()=>{
    if(busy) return;
    busy=true; controls(); get('review').hidden=true;
    const engine = routes[lang.value][button===submit ? 1 : 0];
    show('Compiling & Running…', engine==='local' ? 'Compiler started running…' :
      engine==='judge0' ? 'Compiler started running on judge server…' : 'Compiler started running via Wandbox…');
    try{
      const headers={'Content-Type':'application/json','X-CSRFToken':document.querySelector('[name=csrfmiddlewaretoken]').value};
      if(button===submit && window.crypto?.randomUUID) {
        retryKey ??= crypto.randomUUID();
        headers['Idempotency-Key']=retryKey;
      }
      const res=await fetch(button.dataset.evaluate,{method:'POST',headers,
        body:JSON.stringify({language:lang.value,source_code:read()})});
      const data=await res.json();
      if(!res.ok){show('Execution failed',data.error || 'Please ensure you are signed in and try again.','fail');return;}
      if(button===submit){
        retryKey=null;
        if(!data.preview){
          dirtySinceSubmit = false;
          const target = problemStatuses.find(p => p.id === currentProblemId);
          if (target) {
            target.submitted = true;
            const prevBest = target.status === 'ACCEPTED';
            const nextBest = data.status === 'ACCEPTED';
            if ((nextBest && !prevBest) || (nextBest === prevBest && (data.score ?? 0) >= (target.score ?? 0))) {
              target.status = data.status;
              target.status_label = pretty(data.status);
              target.score = data.score ?? target.score;
              target.max_score = data.max_score ?? target.max_score;
            }
          }
        }
      }
      const lines=[];
      if(data.preview)lines.push('Sample preview only (no score saved).');
      if(data.id){
        lines.push('Submission #'+data.id+' · '+data.passed+'/'+data.total+' tests passed');
        if(data.execution_time_ms!=null)lines.push('Peak execution time: '+data.execution_time_ms+' ms'+
          (data.memory_used_kb!=null?' · '+(data.memory_used_kb/1024).toFixed(1)+' MB':''));
        get('review').hidden=false;
      } else if (!data.preview) lines.push('Sample test run complete (click Submit Code to save your score)');
      if(data.compiler) lines.push(data.compiler);
      for(const s of data.samples)lines.push(['Sample '+s.case+' · '+pretty(s.verdict),s.output,s.error].filter(Boolean).join('\n').trimEnd());
      show((data.preview?'Preview · ':'')+pretty(data.status)+(data.score!=null?' · '+data.score+'/'+data.max_score+' points':''),
        lines.join('\n\n'),data.status==='ACCEPTED'?'pass':'fail');
    } catch { show('Submission status unconfirmed','Please check My submissions before submitting again.','fail'); }
    finally {busy=false;controls();}
  };
})();
