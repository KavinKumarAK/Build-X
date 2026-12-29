(() => {
  const get = id => document.getElementById(id);

  const lang = get('lang');
  const source = get('source');
  const output = get('console-output');

  const run = get('run');
  const submit = get('submit');
  const reset = get('reset-code');

  const routes = JSON.parse(get('routing').textContent);
  const starters = JSON.parse(get('starters').textContent);

  const modes = {
    python: 'python',
    cpp: 'text/x-c++src',
    c: 'text/x-csrc',
    java: 'text/x-java',
    csharp: 'text/x-csharp',
    scala: 'text/x-scala'
  };

  const editor = window.CodeMirror?.fromTextArea(source, {
    lineNumbers: true,
    indentUnit: 4,
    tabSize: 4,
    screenReaderLabel: 'Source code',
    extraKeys: {
      Tab: cm => cm.somethingSelected()
        ? cm.indentSelection('add')
        : cm.replaceSelection('    ')
    }
  });

  editor?.setSize('100%', 342);

  // Full-screen dark mode toggle

  const themeBtn = get('theme-toggle');

  const applyTheme = dark => {
    document.documentElement.classList.toggle(
      'arena-dark-root',
      dark
    );

    document.body.classList.toggle(
      'arena-dark',
      dark
    );

    if (themeBtn) {
      themeBtn.setAttribute(
        'aria-pressed',
        String(dark)
      );

      const label = get('theme-toggle-label');
      const icon = themeBtn.querySelector('i');

      if (label) {
        label.textContent = dark
          ? 'Light mode'
          : 'Dark mode';
      }

      if (icon) {
        icon.className = dark
          ? 'bi bi-sun'
          : 'bi bi-moon-stars';
      }
    }

    editor?.refresh();
  };

  let initialDark = false;

  try {
    initialDark = (
      localStorage.getItem('arena:theme') === 'dark'
    );
  } catch {}

  applyTheme(initialDark);

  themeBtn?.addEventListener('click', () => {
    const next = !document.body.classList.contains(
      'arena-dark'
    );

    try {
      localStorage.setItem(
        'arena:theme',
        next ? 'dark' : 'light'
      );
    } catch {}

    applyTheme(next);
  });

  // Enable Bootstrap tooltips

  if (window.bootstrap?.Tooltip) {
    for (
      const tip of
      document.querySelectorAll('[data-bs-toggle="tooltip"]')
    ) {
      new window.bootstrap.Tooltip(tip);
    }
  }

  // Internal copy-paste enforcement

  const arenaHead = document.querySelector('.arena-head');

  const contestId = arenaHead?.dataset.contestId || '0';
  const userId = arenaHead?.dataset.userId || 'anon';

  const clipKey = (
    'arena:internalClipVariants:' +
    contestId + ':' + userId
  );

  const pasteBanner = get('paste-warning');

  const normalizeClip = text =>
    String(text ?? '').replace(/\r\n?/g, '\n');

  let internalClipVariants = [];

  try {
    const stored = JSON.parse(
      sessionStorage.getItem(clipKey) || '[]'
    );

    if (Array.isArray(stored)) {
      internalClipVariants = stored;
    }
  } catch {}

  let pasteTimer = null;

  const hidePasteWarning = () => {
    if (pasteTimer) {
      clearTimeout(pasteTimer);
      pasteTimer = null;
    }

    if (pasteBanner) {
      pasteBanner.hidden = true;
    }
  };

  const showPasteWarning = message => {
    if (!pasteBanner) {
      return;
    }

    const textEl = get('paste-warning-text');

    if (textEl && message) {
      textEl.textContent = message;
    }

    pasteBanner.hidden = false;

    if (pasteTimer) {
      clearTimeout(pasteTimer);
    }

    pasteTimer = setTimeout(
      hidePasteWarning,
      6000
    );
  };

  get('dismiss-paste-warning')?.addEventListener(
    'click',
    hidePasteWarning
  );

  const recordInternalClipVariants = variants => {
    const cleaned = variants
      .map(normalizeClip)
      .filter(Boolean);

    if (!cleaned.length) {
      return;
    }

    internalClipVariants = [
      ...new Set(cleaned)
    ];

    try {
      sessionStorage.setItem(
        clipKey,
        JSON.stringify(internalClipVariants)
      );
    } catch {}
  };

  const captureEditorSelectionClip = () => {
    if (!editor) {
      const sel = source.value.slice(
        source.selectionStart,
        source.selectionEnd
      );

      recordInternalClipVariants([sel]);

      return;
    }

    if (editor.somethingSelected()) {
      recordInternalClipVariants([
        editor.getSelections().join('\n')
      ]);

      return;
    }

    const lineText = editor.getLine(
      editor.getCursor().line
    ) ?? '';

    recordInternalClipVariants([
      lineText,
      lineText + '\n'
    ]);
  };

  const isAllowedClip = text => {
    const normalized = normalizeClip(text);

    if (!normalized) {
      return true;
    }

    let saved = internalClipVariants;

    if (!saved.length) {
      try {
        const parsed = JSON.parse(
          sessionStorage.getItem(clipKey) || '[]'
        );

        if (Array.isArray(parsed)) {
          saved = parsed;
        }
      } catch {}
    }

    return saved.includes(normalized);
  };

  const editorTarget = editor
    ? editor.getWrapperElement()
    : source;

  let internalDrag = false;

  editorTarget?.addEventListener(
    'copy',
    captureEditorSelectionClip,
    true
  );

  editorTarget?.addEventListener(
    'cut',
    captureEditorSelectionClip,
    true
  );

  editorTarget?.addEventListener(
    'dragstart',
    () => {
      internalDrag = true;
    },
    true
  );

  document.addEventListener(
    'dragend',
    () => {
      internalDrag = false;
    },
    true
  );

  editorTarget?.addEventListener('paste', e => {
    const clipText = e.clipboardData?.getData(
      'text/plain'
    );

    if (
      clipText !== undefined &&
      !isAllowedClip(clipText)
    ) {
      e.preventDefault();
      e.stopPropagation();

      showPasteWarning(
        'This cannot be pasted from an external source. Only code copied within this editor is allowed.'
      );

      return;
    }

    hidePasteWarning();
  }, true);

  editorTarget?.addEventListener('drop', e => {
    if (internalDrag) {
      internalDrag = false;
      return;
    }

    const droppedText = e.dataTransfer?.getData(
      'text/plain'
    );

    if (
      droppedText !== undefined &&
      !isAllowedClip(droppedText)
    ) {
      e.preventDefault();
      e.stopPropagation();

      showPasteWarning(
        'External text cannot be dropped into the editor. Only code copied within this editor is allowed.'
      );
    }
  }, true);

  if (editor) {
    editor.on('beforeChange', (_cm, change) => {
      if (change.origin === 'paste') {
        const pastedText = change.text.join('\n');

        if (!isAllowedClip(pastedText)) {
          change.cancel();

          showPasteWarning(
            'This cannot be pasted from an external source. Only code copied within this editor is allowed.'
          );
        } else {
          hidePasteWarning();
        }
      }
    });
  }

  // Tab-switch and focus-loss warning tracker

  const MAX_TAB_WARNINGS = 3;

  const tabKey = (
    'arena:tabswitches:' +
    contestId + ':' + userId
  );

  const tabModalEl = get('tabWarningModal');
  const tabPill = get('tab-warning-pill');
  const tabCountPill = get('tab-switch-count-pill');

  let tabSwitches = 0;

  try {
    tabSwitches = Math.max(
      0,
      parseInt(
        sessionStorage.getItem(tabKey) || '0',
        10
      ) || 0
    );
  } catch {}

  let tabModal = null;

  if (tabModalEl && window.bootstrap?.Modal) {
    tabModal = new window.bootstrap.Modal(
      tabModalEl
    );

    tabModalEl.addEventListener(
      'hidden.bs.modal',
      () => editor?.focus()
    );
  }

  const renderTabBadge = () => {
    if (tabCountPill) {
      tabCountPill.textContent = String(
        tabSwitches
      );
    }

    if (tabPill) {
      tabPill.classList.toggle(
        'is-warn',
        tabSwitches > 0 &&
        tabSwitches <= MAX_TAB_WARNINGS
      );

      tabPill.classList.toggle(
        'is-danger',
        tabSwitches > MAX_TAB_WARNINGS
      );
    }
  };

  renderTabBadge();

  const updateTabModalContent = count => {
    const titleEl = get('tabWarningTitle');

    const badgeEl = get(
      'tab-warning-count-badge'
    );

    const msgEl = get('tab-warning-message');

    if (count <= MAX_TAB_WARNINGS) {
      if (titleEl) {
        titleEl.innerHTML =
          '<i class="bi bi-exclamation-triangle-fill me-2" aria-hidden="true"></i>Tab Switch Warning';
      }

      if (badgeEl) {
        badgeEl.textContent =
          'Tab Switches: ' +
          count + ' / ' + MAX_TAB_WARNINGS;
      }

      if (msgEl) {
        msgEl.textContent =
          'Warning ' +
          count + ' of ' + MAX_TAB_WARNINGS +
          ': Switching tabs or leaving the coding window is not permitted during this contest. Please stay on this tab.';
      }
    } else {
      if (titleEl) {
        titleEl.innerHTML =
          '<i class="bi bi-shield-x me-2" aria-hidden="true"></i>Tab Switch Limit Exceeded';
      }

      if (badgeEl) {
        badgeEl.textContent =
          'Limit Exceeded: ' +
          count + ' / ' + MAX_TAB_WARNINGS;
      }

      if (msgEl) {
        msgEl.textContent =
          'You have exceeded the maximum limit of ' +
          MAX_TAB_WARNINGS +
          ' tab-switch warnings (total switches: ' +
          count +
          '). Please remain on this contest tab.';
      }
    }
  };

  let isNavigating = false;
  let suppressBlur = false;
  let lastSwitchAt = 0;
  let blurCheckTimer = null;

  document.addEventListener('click', e => {
    const link = e.target?.closest?.('a[href]');

    if (
      link &&
      link.target !== '_blank' &&
      !e.ctrlKey &&
      !e.metaKey &&
      !e.shiftKey
    ) {
      isNavigating = true;
    }
  }, true);

  window.addEventListener('pagehide', () => {
    isNavigating = true;
  });

  window.addEventListener('beforeunload', () => {
    isNavigating = true;
  });

  const recordTabSwitch = () => {
    if (ended || isNavigating || suppressBlur) {
      return;
    }

    const now = Date.now();

    if (now - lastSwitchAt < 900) {
      return;
    }

    lastSwitchAt = now;

    tabSwitches += 1;

    try {
      sessionStorage.setItem(
        tabKey,
        String(tabSwitches)
      );
    } catch {}

    renderTabBadge();

    updateTabModalContent(tabSwitches);

    if (tabModal) {
      tabModal.show();
    } else if (tabModalEl) {
      tabModalEl.classList.add('show');
    }
  };

  document.addEventListener(
    'visibilitychange',
    () => {
      if (document.hidden) {
        recordTabSwitch();
      }
    }
  );

  window.addEventListener('blur', () => {
    if (blurCheckTimer) {
      clearTimeout(blurCheckTimer);
    }

    blurCheckTimer = setTimeout(() => {
      if (suppressBlur) {
        return;
      }

      if (
        document.activeElement &&
        document.activeElement.tagName === 'SELECT'
      ) {
        return;
      }

      if (
        document.hidden ||
        !document.hasFocus()
      ) {
        recordTabSwitch();
      }
    }, 180);
  });

  window.addEventListener('focus', () => {
    if (blurCheckTimer) {
      clearTimeout(blurCheckTimer);

      blurCheckTimer = null;
    }
  });

  // Editor state and draft persistence

  const read = () => editor
    ? editor.getValue()
    : source.value;

  const drafts = {};

  let key;
  let busy = false;
  let ended = false;
  let retryKey = null;
  let dirtySinceSubmit = false;

  const problemStatuses = JSON.parse(
    get('problem-statuses')?.textContent || '[]'
  );

  const finishModalEl = get('finishContestModal');

  const currentProblemId = Number(
    finishModalEl?.dataset.currentProblem || 0
  );

  function save() {
    drafts[key] = read();

    try {
      sessionStorage.setItem(
        key,
        drafts[key]
      );

      get('draft').textContent =
        'Auto-saved in browser';

    } catch {
      get('draft').textContent =
        'Saved in session memory';
    }

    retryKey = null;
  }

  function controls() {
    const [samples, grading] = (
      routes[lang.value] ||
      ['unavailable', 'unavailable']
    );

    lang.disabled = reset.disabled = busy;

    run.disabled = (
      busy ||
      ended ||
      samples === 'unavailable'
    );

    submit.disabled = (
      busy ||
      ended ||
      grading === 'unavailable'
    );

    let note = '';

    if (
      samples === 'wandbox' ||
      grading === 'preview'
    ) {
      note +=
        'Wandbox evaluates your code on public sample inputs only. Do not paste confidential code. ';
    }

    if (
      lang.value === 'java' &&
      samples === 'wandbox'
    ) {
      note +=
        'Name the entry class Main without the public modifier for Wandbox. ';
    }

    if (grading === 'local') {
      note +=
        'Python compiler ready · Submit Code evaluates all test cases and saves your score.';
    }

    if (grading === 'judge0') {
      note += (
        samples === 'judge0'
          ? 'Compile and Run and Submit Code evaluate via'
          : 'Submit Code evaluates via'
      ) + ' the configured judge server.';
    }

    if (grading === 'unavailable') {
      note +=
        'Compiler grading for this language requires Judge0 server configuration.';
    }

    get('engine-note').textContent = ended
      ? 'This contest has ended.'
      : note;
  }

  function loadCode(initial) {
    source.value = initial;

    editor?.setOption(
      'mode',
      modes[lang.value] || 'text/plain'
    );

    editor?.setValue(initial);

    editor?.clearHistory();

    save();
  }

  lang.onchange = () => {
    key = source.dataset.prefix + lang.value;

    let saved;

    try {
      saved = sessionStorage.getItem(key);
    } catch {}

    loadCode(
      drafts[key] ??
      saved ??
      starters[lang.value] ??
      ''
    );

    controls();
  };

  lang.onchange();

  if (editor) {
    editor.on('change', (_cm, change) => {
      save();

      if (change?.origin !== 'setValue') {
        dirtySinceSubmit = true;
      }
    });
  } else {
    source.oninput = () => {
      save();

      dirtySinceSubmit = true;
    };
  }

  // Contest completion modal

  if (finishModalEl) {
    const renderFinishSummary = () => {
      const list = get('finish-problem-list');

      const unsavedNote = get(
        'finish-unsaved-note'
      );

      const errEl = get('finish-error');

      if (errEl) {
        errEl.hidden = true;
        errEl.textContent = '';
      }

      if (unsavedNote) {
        unsavedNote.hidden = !dirtySinceSubmit;
      }

      if (list) {
        list.replaceChildren();

        for (const p of problemStatuses) {
          const item = document.createElement('li');

          item.className =
            'list-group-item d-flex justify-content-between align-items-center gap-2';

          const titleSpan = document.createElement(
            'span'
          );

          titleSpan.textContent =
            p.order + ' · ' + p.title;

          const badge = document.createElement('span');

          if (!p.submitted) {
            badge.className =
              'badge text-bg-warning';

            badge.textContent =
              'Not submitted';

          } else if (p.status === 'ACCEPTED') {
            badge.className =
              'badge text-bg-success';

            badge.textContent =
              'Accepted · ' +
              p.score + '/' +
              p.max_score + ' pts';

          } else {
            badge.className =
              'badge text-bg-secondary';

            badge.textContent = (
              p.status_label ||
              pretty(p.status)
            ) +
              ' · ' +
              p.score + '/' +
              p.max_score + ' pts';
          }

          item.append(titleSpan, badge);

          list.appendChild(item);
        }
      }
    };

    finishModalEl.addEventListener(
      'show.bs.modal',
      renderFinishSummary
    );

    const confirmFinishBtn = get(
      'confirm-finish-contest'
    );

    const cancelFinishBtn = get(
      'cancel-finish-contest'
    );

    confirmFinishBtn?.addEventListener(
      'click',
      async () => {
        const errEl = get('finish-error');

        confirmFinishBtn.disabled = true;

        if (cancelFinishBtn) {
          cancelFinishBtn.disabled = true;
        }

        confirmFinishBtn.textContent =
          'Submitting Contest…';

        if (errEl) {
          errEl.hidden = true;
          errEl.textContent = '';
        }

        isNavigating = true;
        ended = true;

        controls();

        try {
          const res = await fetch(
            finishModalEl.dataset.finishUrl,
            {
              method: 'POST',
              headers: {
                'X-CSRFToken': document.querySelector(
                  '[name=csrfmiddlewaretoken]'
                ).value
              }
            }
          );

          const data = await res.json();

          if (!res.ok) {
            throw new Error(
              data.error ||
              'Could not submit contest.'
            );
          }

          window.location.href =
            data.redirect_url;

        } catch (err) {
          isNavigating = false;
          ended = false;

          controls();

          confirmFinishBtn.disabled = false;

          if (cancelFinishBtn) {
            cancelFinishBtn.disabled = false;
          }

          confirmFinishBtn.textContent =
            'Submit Contest';

          if (errEl) {
            errEl.textContent =
              err?.message ||
              'Unable to finish contest right now. Please try again.';

            errEl.hidden = false;
          }
        }
      }
    );
  }

  // Reset editor

  reset.onclick = () => {
    suppressBlur = true;

    const confirmed = confirm(
      'Reset editor to the starter code? Your current draft will be replaced.'
    );

    setTimeout(() => {
      suppressBlur = false;
    }, 150);

    if (confirmed) {
      loadCode(
        starters[lang.value] || ''
      );
    }
  };

  // Contest countdown

  const clock = get('countdown');

  if (clock) {
    const update = () => {
      const remaining = Math.max(
        0,
        Math.ceil(
          (
            Date.parse(clock.dataset.end) -
            Date.now()
          ) / 1000
        )
      );

      const format = n =>
        String(n).padStart(2, '0');

      clock.textContent = remaining
        ? [
            Math.floor(remaining / 3600),
            Math.floor(remaining / 60) % 60,
            remaining % 60
          ].map(format).join(':') + ' left'
        : 'Ended';

      if (!remaining) {
        ended = true;

        controls();
      }
    };

    update();

    setInterval(update, 1000);
  }

  // Evaluation display helpers

  function show(title, text, kind = '') {
    get('result-heading').textContent = title;

    get('response-box').className =
      'verdict ' + kind;

    output.textContent = text;
  }

  const pretty = value =>
    String(value || '')
      .replaceAll('_', ' ')
      .toLowerCase()
      .replace(/^./, c => c.toUpperCase());

  const excludedStatuses = new Set([
    'PENDING',
    'RUNNING',
    'SYSTEM_ERROR',
    'DISQUALIFIED'
  ]);

  const pause = milliseconds =>
    new Promise(resolve =>
      setTimeout(resolve, milliseconds)
    );

  let retryFingerprint = null;

  // Idempotency request identifiers

  function createRequestId() {
    if (window.crypto?.randomUUID) {
      return window.crypto.randomUUID();
    }

    return (
      Date.now().toString(36) +
      '-' +
      Math.random().toString(36).slice(2)
    );
  }

  // Asynchronous submission status display

  function showQueueStatus(data) {
    const lines = [
      'Submission #' + data.id,
      'Your code has been saved.'
    ];

    let title = 'Submission queued';

    if (data.status === 'RUNNING') {
      title = 'Evaluating submission...';

      lines.push(
        'The judge is evaluating your test cases.'
      );

    } else if (data.retry_count > 0) {
      title = 'Waiting for automatic retry';

      lines.push(
        'A temporary evaluation error occurred.'
      );

      lines.push(
        'The worker will retry automatically.'
      );

    } else {
      lines.push(
        'Waiting for an available judge execution slot.'
      );
    }

    if (data.attempt_count > 0) {
      lines.push(
        'Evaluation attempts: ' +
        data.attempt_count
      );
    }

    lines.push(
      'You do not need to submit your code again.'
    );

    get('review').hidden = !problemStatuses.some(
      p => p.id === data.problem_id
    );

    show(
      title,
      lines.join('\n\n')
    );
  }

  // Retrieve submission status with request timeout

  async function getStatusJSON(url) {
    const target = new URL(
      url,
      window.location.href
    );

    if (
      target.origin !== window.location.origin
    ) {
      throw new Error(
        'Invalid submission status URL.'
      );
    }

    const controller = new AbortController();

    const timeout = setTimeout(
      () => controller.abort(),
      10000
    );

    try {
      const response = await fetch(target, {
        method: 'GET',
        cache: 'no-store',
        credentials: 'same-origin',
        signal: controller.signal
      });

      if (!response.ok) {
        const error = new Error(
          'Unable to retrieve submission status.'
        );

        error.status = response.status;

        throw error;
      }

      return await response.json();

    } finally {
      clearTimeout(timeout);
    }
  }

  // Background submission polling

  async function pollSubmission(initialData) {
    let data = initialData;

    let failures = 0;

    const deadline = Date.now() + 120000;

    const submissionId = data.id;

    const pollURL = data.poll_url;

    while (!data.terminal) {
      showQueueStatus(data);

      if (Date.now() >= deadline) {
        show(
          'Submission still processing',
          'Submission #' + submissionId +
          ' is saved and may still be evaluating.\n\n' +
          'Refresh this page to resume monitoring, ' +
          'or check My submissions.'
        );

        return null;
      }

      // Add jitter to distribute polling requests.
      // Hidden browser tabs poll less frequently.

      const delay = (
        document.hidden ? 5000 : 2000
      ) + Math.floor(Math.random() * 500);

      await pause(delay);

      try {
        const next = await getStatusJSON(
          pollURL
        );

        if (next.id !== submissionId) {
          throw new Error(
            'Unexpected submission status response.'
          );
        }

        data = next;

        failures = 0;

      } catch (error) {
        failures++;

        if (
          error.status === 401 ||
          error.status === 404 ||
          failures >= 4
        ) {
          show(
            'Submission status unconfirmed',
            'Your submission #' + submissionId +
            ' may still be evaluating.\n\n' +
            'Refresh the page or check My submissions ' +
            'before submitting again.',
            'fail'
          );

          return null;
        }

        show(
          'Reconnecting...',
          'The submission is already saved. ' +
          'Retrying the status connection.'
        );

        await pause(
          Math.min(
            2000 * failures,
            10000
          )
        );
      }
    }

    return data;
  }

  // Preserve the best evaluated problem result

  function updateProblemStatus(data, problemId) {
    const target = problemStatuses.find(
      p => p.id === problemId
    );

    if (!target || data.preview) {
      return;
    }

    const previousEvaluated = (
      target.submitted &&
      !excludedStatuses.has(target.status)
    );

    const nextEvaluated = (
      !excludedStatuses.has(data.status)
    );

    if (
      previousEvaluated &&
      !nextEvaluated
    ) {
      return;
    }

    if (data.status === 'DISQUALIFIED') {
      return;
    }

    const previousAccepted = (
      target.status === 'ACCEPTED'
    );

    const nextAccepted = (
      data.status === 'ACCEPTED'
    );

    const shouldReplace = (
      !previousEvaluated ||
      (
        nextAccepted &&
        !previousAccepted
      ) ||
      (
        previousAccepted === nextAccepted &&
        (data.score ?? 0) >= (target.score ?? 0)
      )
    );

    target.submitted = true;

    if (shouldReplace) {
      target.status = data.status;

      target.status_label = pretty(
        data.status
      );

      target.score = (
        data.score ?? target.score
      );

      target.max_score = (
        data.max_score ?? target.max_score
      );
    }
  }

  // Render final evaluation result

  function renderEvaluation(data) {
    const lines = [];

    if (data.preview) {
      lines.push(
        'Sample preview only (no score saved).'
      );
    }

    if (data.id) {
      if (data.status === 'SYSTEM_ERROR') {
        lines.push(
          'Submission #' + data.id
        );

      } else {
        lines.push(
          'Submission #' + data.id +
          ' · ' + data.passed +
          '/' + data.total +
          ' tests passed'
        );
      }

      if (data.execution_time_ms != null) {
        lines.push(
          'Peak execution time: ' +
          data.execution_time_ms + ' ms' +
          (
            data.memory_used_kb != null
              ? ' · ' +
                (data.memory_used_kb / 1024)
                  .toFixed(1) + ' MB'
              : ''
          )
        );
      }

      const belongsToContest = (
        data.problem_id == null ||
        problemStatuses.some(
          p => p.id === data.problem_id
        )
      );

      get('review').hidden = !belongsToContest;

    } else if (!data.preview) {
      lines.push(
        'Sample test run complete ' +
        '(click Submit Code to save your score)'
      );
    }

    if (data.message) {
      lines.push(data.message);
    }

    if (data.compiler) {
      lines.push(data.compiler);
    }

    for (const sample of data.samples || []) {
      lines.push(
        [
          'Sample ' + sample.case +
          ' · ' + pretty(sample.verdict),
          sample.output,
          sample.error
        ]
          .filter(Boolean)
          .join('\n')
          .trimEnd()
      );
    }

    const title = (
      (data.preview ? 'Preview · ' : '') +
      pretty(data.status) +
      (
        data.score != null &&
        data.status !== 'SYSTEM_ERROR'
          ? ' · ' + data.score +
            '/' + data.max_score + ' points'
          : ''
      )
    );

    show(
      title,
      lines.join('\n\n'),
      data.status === 'ACCEPTED'
        ? 'pass'
        : 'fail'
    );
  }

  // Run and Submit Code button handlers

  for (const button of [run, submit]) {
    button.onclick = async () => {
      if (busy || ended) {
        return;
      }

      busy = true;

      controls();

      get('review').hidden = true;

      const isSubmit = button === submit;

      const submittedProblem = currentProblemId;

      const submittedLanguage = lang.value;

      const submittedSource = read();

      const payload = {
        language: submittedLanguage,
        source_code: submittedSource
      };

      const fingerprint = JSON.stringify(
        payload
      );

      const engine = routes[
        submittedLanguage
      ]?.[isSubmit ? 1 : 0];

      // Preserve official compiler wording.
      // Queued submissions must not claim to be running yet.

      show(
        isSubmit
          ? 'Submitting code…'
          : 'Compiling & Running…',

        isSubmit
          ? 'Sending code for evaluation…'
          : engine === 'local'
            ? 'Compiler started running…'
            : engine === 'judge0'
              ? 'Compiler started running on judge server…'
              : 'Compiler started running via Wandbox…'
      );

      try {
        const headers = {
          'Content-Type': 'application/json',

          'X-CSRFToken': document.querySelector(
            '[name=csrfmiddlewaretoken]'
          ).value
        };

        if (isSubmit) {
          if (retryFingerprint !== fingerprint) {
            retryKey = null;

            retryFingerprint = fingerprint;
          }

          retryKey ??= createRequestId();

          headers['Idempotency-Key'] = retryKey;
        }

        const response = await fetch(
          button.dataset.evaluate,
          {
            method: 'POST',
            headers,
            body: fingerprint
          }
        );

        let data = await response.json();

        if (!response.ok) {
          show(
            'Execution failed',
            data.error ||
            'Please ensure you are signed in ' +
            'and try again.',
            'fail'
          );

          return;
        }

        // Asynchronous evaluation path

        if (
          isSubmit &&
          data.queued &&
          !data.terminal
        ) {
          showQueueStatus(data);

          data = await pollSubmission(
            data
          );

          if (data === null) {
            return;
          }
        }

        // Final asynchronous verdict or
        // the original synchronous response

        if (isSubmit) {
          retryKey = null;

          retryFingerprint = null;

          if (!data.preview) {
            updateProblemStatus(
              data,
              submittedProblem
            );

            if (
              !excludedStatuses.has(data.status) &&
              currentProblemId === submittedProblem &&
              lang.value === submittedLanguage &&
              read() === submittedSource
            ) {
              dirtySinceSubmit = false;
            }
          }
        }

        renderEvaluation(data);

      } catch (error) {
        show(
          'Submission status unconfirmed',
          'Please check My submissions before ' +
          'submitting again.',
          'fail'
        );

      } finally {
        busy = false;

        controls();
      }
    };
  }

  // Resume pending submissions after refreshing the page

  async function resumeOutstandingSubmission() {
    if (busy) {
      return;
    }

    busy = true;

    controls();

    let pending = null;

    try {
      const result = await getStatusJSON(
        '/api/submissions/active/'
      );

      pending = result.submission;

      if (!pending) {
        return;
      }

      const final = await pollSubmission(
        pending
      );

      if (final !== null) {
        updateProblemStatus(
          final,
          final.problem_id
        );

        renderEvaluation(final);
      }

    } catch (error) {
      if (pending) {
        show(
          'Submission status unconfirmed',
          'Refresh the page or check ' +
          'My submissions.',
          'fail'
        );
      }

    } finally {
      busy = false;

      controls();
    }
  }

  resumeOutstandingSubmission();

})();