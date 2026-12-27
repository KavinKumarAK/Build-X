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
  const read = () => editor ? editor.getValue() : source.value;
  const drafts = {};
  let key, busy = false, ended = false, retryKey = null;
  function save(){
    drafts[key] = read();
    try { sessionStorage.setItem(key, drafts[key]); get('draft').textContent = 'Saved in this tab'; }
    catch { get('draft').textContent='In memory only'; }
    retryKey = null;
  }
  function controls(){
    const [samples,grading] = routes[lang.value] || ['unavailable','unavailable'];
    lang.disabled = reset.disabled = busy;
    run.disabled = busy || ended || samples === 'unavailable';
    submit.disabled = busy || ended || grading === 'unavailable';
    let note = '';
    if (samples==='wandbox' || grading==='preview')
      note += 'Wandbox receives your code and public inputs. Use non-confidential code only. ';
    if (lang.value==='java' && samples==='wandbox') note += 'Use class Main without public for Wandbox. ';
    if (grading==='local') note += 'Local Python · Submit checks all cases privately and saves your score.';
    if (grading==='judge0') note += (samples==='judge0' ? 'Run Samples and Submit use' : 'Submit uses') + ' the configured Judge0 server.';
    if (grading==='unavailable') note += 'Official grading for this language needs a configured Judge0 server.';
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
  if(editor) editor.on('change',save); else source.oninput=save;
  reset.onclick=()=>{if(confirm('Replace this draft with the starter code?')) loadCode(starters[lang.value] || '');};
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
    show('Evaluating…', engine==='local' ? 'Starting the Python sandbox…' :
      engine==='judge0' ? 'Waiting for Judge0…' : 'Waiting for Wandbox…');
    try{
      const headers={'Content-Type':'application/json','X-CSRFToken':document.querySelector('[name=csrfmiddlewaretoken]').value};
      if(button===submit && window.crypto?.randomUUID) {
        retryKey ??= crypto.randomUUID();
        headers['Idempotency-Key']=retryKey;
      }
      const res=await fetch(button.dataset.evaluate,{method:'POST',headers,
        body:JSON.stringify({language:lang.value,source_code:read()})});
      const data=await res.json();
      if(!res.ok){show('Could not evaluate',data.error || 'Check your login and try again.','fail');return;}
      if(button===submit)retryKey=null;
      const lines=[];
      if(data.preview)lines.push('Public preview only. No score saved.');
      if(data.id){
        lines.push('Submission #'+data.id+' · '+data.passed+'/'+data.total+' tests passed');
        if(data.execution_time_ms!=null)lines.push('Peak per case · '+data.execution_time_ms+' ms'+
          (data.memory_used_kb!=null?' · '+(data.memory_used_kb/1024).toFixed(1)+' MB':''));
        get('review').hidden=false;
      } else if (!data.preview) lines.push('Unscored sample run');
      if(data.compiler) lines.push(data.compiler);
      for(const s of data.samples)lines.push(['Sample '+s.case+' · '+pretty(s.verdict),s.output,s.error].filter(Boolean).join('\n').trimEnd());
      show((data.preview?'Preview · ':'')+pretty(data.status)+(data.score!=null?' · '+data.score+'/'+data.max_score+' points':''),
        lines.join('\n\n'),data.status==='ACCEPTED'?'pass':'fail');
    } catch { show('Result unconfirmed','Check My submissions before retrying.','fail'); }
    finally {busy=false;controls();}
  };
})();
