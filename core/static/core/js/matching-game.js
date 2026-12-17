(function () {
  const config = document.getElementById('match-config');
  const arena = document.querySelector('[data-matching-game]');
  if (!config || !arena) return;

  const board = arena.querySelector('[data-match-board]');
  const svg = arena.querySelector('[data-match-lines]');
  const leftButtons = Array.from(arena.querySelectorAll('.matching-left'));
  const rightButtons = Array.from(arena.querySelectorAll('.matching-right'));
  const statusEl = arena.querySelector('[data-match-status]');
  const overlay = arena.querySelector('[data-match-overlay]');
  const overlayTitle = arena.querySelector('[data-match-overlay-title]');
  const overlayCopy = arena.querySelector('[data-match-overlay-copy]');
  const submittedCopy = arena.querySelector('[data-match-submitted-copy]');
  const returnBtn = arena.querySelector('[data-match-return]');
  const startBtn = arena.querySelector('[data-match-start]');
  const startError = arena.querySelector('[data-match-start-error]');
  const checkBtn = arena.querySelector('[data-match-check]');
  const resetBtn = arena.querySelector('[data-match-reset]');
  const livesEl = arena.querySelector('[data-match-lives]');
  const timeEl = arena.querySelector('[data-match-time]');
  const progressEl = arena.querySelector('[data-match-progress]');
  const pairs = {};
  const rightUsage = {};
  const colors = ['#ff79c6', '#8be9fd', '#bd93f9', '#50fa7b', '#ffb86c', '#f1fa8c', '#ff6e6e', '#64d8cb', '#a78bfa', '#38bdf8'];
  let selectedLeft = null;
  let active = config.dataset.remaining !== '0';
  let remaining = parseInt(config.dataset.remaining, 10) || 600;
  let lives = parseInt(config.dataset.lives, 10) || 5;
  let resetUsed = config.dataset.resetUsed === '1';
  let timer = null;
  let locked = false;
  let dragLeft = null;
  let temporaryLine = null;

  function csrfToken() {
    const input = config.querySelector('input[name="csrfmiddlewaretoken"]');
    return input ? input.value : '';
  }

  let saveChain = Promise.resolve();
  let lastSavedSnapshot = null;
  let timeUpHandled = false;

  function queueSaveAnswers(force) {
    const saveUrl = config.dataset.saveUrl;
    if (!saveUrl || (!active && !force)) return saveChain;
    const snapshot = JSON.stringify({ matches: { ...pairs } });
    if (snapshot === lastSavedSnapshot) return saveChain;
    lastSavedSnapshot = snapshot;
    saveChain = saveChain.then(async () => {
      try {
        await fetch(saveUrl, {
          method: 'POST',
          credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
          body: snapshot,
        });
      } catch (error) {
        lastSavedSnapshot = null;
      }
    });
    return saveChain;
  }

  function showSubmittedOverlay(message, timedOut) {
    if (timer) clearInterval(timer);
    timer = null;
    locked = true;
    active = false;
    leftButtons.concat(rightButtons).forEach(button => button.classList.add('is-locked'));
    overlayTitle.textContent = timedOut ? "Time's Up" : 'Answers submitted';
    overlayCopy.classList.add('d-none');
    submittedCopy.classList.remove('d-none');
    if (message) submittedCopy.textContent = message;
    startBtn.classList.add('d-none');
    returnBtn.classList.remove('d-none');
    overlay.classList.add('is-visible');
    updateControls();
  }

  async function handleTimeUp() {
    if (timeUpHandled) return;
    timeUpHandled = true;
    locked = true;
    updateControls();
    await queueSaveAnswers(true);
    try {
      const response = await fetch(config.dataset.submitUrl, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
        body: JSON.stringify({ matches: pairs, timed_out: true }),
      });
      const data = await response.json().catch(() => ({}));
      if (response.ok && data.ok) {
        showSubmittedOverlay(data.message, true);
        setStatus(data.message);
        return;
      }
    } catch (error) {
      // Fall through: server finalizes from progressively saved answers.
    }
    lockMission('expired');
    setStatus("Time's up. Your answered questions have been recorded.");
  }

  function setStatus(text) {
    statusEl.textContent = text;
  }

  function formatTime(seconds) {
    const safe = Math.max(0, seconds);
    return `${String(Math.floor(safe / 60)).padStart(2, '0')}:${String(safe % 60).padStart(2, '0')}`;
  }

  function rightButton(text) {
    return rightButtons.find(button => button.dataset.rightText === text) || null;
  }

  function setPairColor(leftId, color) {
    const left = leftButtons.find(button => button.dataset.leftId === leftId);
    const rightText = pairs[leftId];
    const right = rightText ? rightButton(rightText) : null;
    [left, right].filter(Boolean).forEach(button => {
      button.style.setProperty('--pair-color', color);
    });
  }

  function clearPair(leftId) {
    const rightText = pairs[leftId];
    if (rightText) delete rightUsage[rightText];
    delete pairs[leftId];
  }

  function refresh() {
    leftButtons.forEach((button, index) => {
      const paired = Boolean(pairs[button.dataset.leftId]);
      button.classList.toggle('is-paired', paired);
      button.style.setProperty('--pair-color', paired ? colors[index % colors.length] : '#9b78ff');
      if (paired) setPairColor(button.dataset.leftId, colors[index % colors.length]);
    });
    rightButtons.forEach(button => {
      button.classList.toggle('is-paired', Object.prototype.hasOwnProperty.call(rightUsage, button.dataset.rightText));
    });
    progressEl.textContent = Object.keys(pairs).length;
    updateControls();
    drawLines();
  }

  function updateControls() {
    checkBtn.disabled = locked || !active || Object.keys(pairs).length < leftButtons.length;
    resetBtn.disabled = locked || !active || resetUsed;
    resetBtn.textContent = resetUsed ? 'Reset used' : 'Reset (1 left)';
  }

  function drawLines() {
    if (window.matchMedia('(max-width: 640px)').matches) {
      svg.innerHTML = '';
      return;
    }
    svg.setAttribute('viewBox', `0 0 ${board.clientWidth} ${board.clientHeight}`);
    svg.setAttribute('width', board.clientWidth);
    svg.setAttribute('height', board.clientHeight);
    svg.innerHTML = temporaryLine ? temporaryLine : '';
    leftButtons.forEach((left, index) => {
      const rightText = pairs[left.dataset.leftId];
      if (!rightText) return;
      const right = rightButton(rightText);
      if (!right) return;
      const boardRect = board.getBoundingClientRect();
      const leftRect = left.getBoundingClientRect();
      const rightRect = right.getBoundingClientRect();
      const x1 = leftRect.right - boardRect.left;
      const y1 = leftRect.top + leftRect.height / 2 - boardRect.top;
      const x2 = rightRect.left - boardRect.left;
      const y2 = rightRect.top + rightRect.height / 2 - boardRect.top;
      const curve = Math.max(40, Math.abs(x2 - x1) * .45);
      const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      path.setAttribute('d', `M ${x1} ${y1} C ${x1 + curve} ${y1}, ${x2 - curve} ${y2}, ${x2} ${y2}`);
      path.setAttribute('fill', 'none');
      path.setAttribute('stroke', colors[index % colors.length]);
      path.setAttribute('stroke-width', '4');
      path.setAttribute('stroke-linecap', 'round');
      svg.appendChild(path);
    });
  }

  function selectLeft(button) {
    if (locked || !active) return;
    leftButtons.forEach(other => {
      other.classList.remove('is-selected');
      other.removeAttribute('aria-pressed');
    });
    selectedLeft = button;
    button.classList.add('is-selected');
    button.setAttribute('aria-pressed', 'true');
    setStatus('Now tap the matching answer on the right.');
  }

  function assignRight(right) {
    if (!selectedLeft || locked || !active) return;
    const leftId = selectedLeft.dataset.leftId;
    const rightText = right.dataset.rightText;
    const previousLeft = rightUsage[rightText];
    if (previousLeft && previousLeft !== leftId) clearPair(previousLeft);
    if (pairs[leftId] && pairs[leftId] !== rightText) {
      delete rightUsage[pairs[leftId]];
    }
    pairs[leftId] = rightText;
    rightUsage[rightText] = leftId;
    selectedLeft.classList.remove('is-selected');
    selectedLeft.removeAttribute('aria-pressed');
    selectedLeft = null;
    refresh();
    queueSaveAnswers();
    setStatus('Paired. Tap another term to keep matching.');
  }

  leftButtons.forEach(button => {
    button.addEventListener('click', () => {
      if (locked || !active) return;
      if (button.classList.contains('is-paired')) {
        clearPair(button.dataset.leftId);
        button.classList.remove('is-selected', 'is-paired', 'is-correct', 'is-wrong');
        refresh();
        queueSaveAnswers();
        setStatus('Match removed. Tap a term to pair it again.');
        return;
      }
      selectLeft(button);
    });
  });

  rightButtons.forEach(button => {
    button.addEventListener('click', () => {
      if (!active || locked) return;
      if (!selectedLeft) {
        setStatus('Choose a term on the left first.');
        return;
      }
      assignRight(button);
    });
  });

  resetBtn.addEventListener('click', async () => {
    if (locked || !active || resetUsed) return;
    resetBtn.disabled = true;
    try {
      const response = await fetch(config.dataset.resetUrl, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'X-CSRFToken': csrfToken(), 'X-Requested-With': 'XMLHttpRequest' },
      });
      const data = await response.json();
      if (!response.ok || !data.ok) {
        if (data.reset_used) resetUsed = true;
        throw new Error(data.error === 'reset_already_used'
          ? 'Your one reset has already been used.'
          : data.error === 'expired'
            ? 'The mission timer has expired.'
            : 'Unable to reset this mission. Please try again.');
      }
      resetUsed = true;
      Object.keys(pairs).forEach(clearPair);
      selectedLeft = null;
      leftButtons.concat(rightButtons).forEach(button => button.classList.remove('is-selected', 'is-paired', 'is-correct', 'is-wrong'));
      refresh();
      queueSaveAnswers();
      setStatus('Board reset. Your one reset has been used.');
    } catch (error) {
      setStatus(error instanceof Error ? error.message : 'Unable to reset this mission. Please try again.');
      updateControls();
    }
  });

  function startTimer() {
    if (timer) clearInterval(timer);
    timer = setInterval(() => {
      remaining = Math.max(0, remaining - 1);
      timeEl.textContent = formatTime(remaining);
      if (remaining <= 30) timeEl.parentElement.classList.add('text-danger');
      if (remaining === 0) {
        clearInterval(timer);
        timer = null;
        handleTimeUp();
      }
    }, 1000);
  }

  function lockMission(status, message) {
    locked = true;
    leftButtons.concat(rightButtons).forEach(button => button.classList.add('is-locked'));
    updateControls();
    overlayTitle.textContent = status === 'failed' ? 'Out of Lives' : status === 'expired' ? "Time's Up" : 'Mission Complete';
    startBtn.textContent = status === 'completed'
      ? (config.dataset.completed === '1' ? 'Practice Again' : 'Play Again')
      : 'Try Again';
    if (status === 'completed') {
      overlayCopy.textContent = message || 'All pairs linked successfully!';
    } else {
      overlayCopy.textContent = status === 'failed' ? 'No lives remain for this attempt.' : 'The 10-minute timer has ended.';
    }
    overlay.classList.add('is-visible');
  }

  startBtn.addEventListener('click', async () => {
    const originalLabel = startBtn.textContent;
    startBtn.disabled = true;
    startBtn.textContent = 'Starting...';
    startError.textContent = '';
    setStatus('');
    try {
      const response = await fetch(config.dataset.startUrl, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'X-CSRFToken': csrfToken(), 'X-Requested-With': 'XMLHttpRequest' },
      });
      let data;
      try {
        data = await response.json();
      } catch (error) {
        throw new Error(`The server returned an unexpected response (HTTP ${response.status}).`);
      }
      if (!response.ok || !data.ok) {
        if (data.error === 'already_submitted') {
          showSubmittedOverlay("Time's up! Your answered questions were recorded and submitted to your faculty.", true);
          return;
        }
        const messages = {
          locked: 'This activity is locked.',
          not_found: 'This activity is no longer available.',
          not_matching: 'This activity is not a matching mission.',
          student_not_found: 'Your student profile could not be found.',
        };
        throw new Error(messages[data.error] || `Unable to start this mission (HTTP ${response.status}).`);
      }
      remaining = data.remaining_seconds;
      lives = data.lives_remaining;
      resetUsed = Boolean(data.reset_used);
      livesEl.textContent = lives;
      timeEl.textContent = formatTime(remaining);
      active = true;
      locked = false;
      timeUpHandled = false;
      if (!data.resume) {
        Object.keys(pairs).forEach(clearPair);
        selectedLeft = null;
        lastSavedSnapshot = null;
        refresh();
      }
      leftButtons.concat(rightButtons).forEach(button => button.classList.remove('is-locked'));
      checkBtn.disabled = false;
      updateControls();
      overlay.classList.remove('is-visible');
      startTimer();
    } catch (error) {
      startError.textContent = error instanceof Error ? error.message : 'Unable to start this mission. Please try again.';
      startBtn.disabled = false;
      startBtn.textContent = originalLabel;
    }
  });

  checkBtn.addEventListener('click', async () => {
    if (locked || !active) return;
    if (Object.keys(pairs).length < leftButtons.length) {
      setStatus(`Link all ${leftButtons.length} terms first (${Object.keys(pairs).length}/${leftButtons.length} linked).`);
      return;
    }
    checkBtn.disabled = true;
    await queueSaveAnswers(true);
    const response = await fetch(config.dataset.submitUrl, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
      body: JSON.stringify({ matches: pairs }),
    });
    const data = await response.json();
    if (!response.ok) {
      if (data.timed_out || data.status === 'EXPIRED') {
        showSubmittedOverlay("Time's up! Your answered questions were recorded and submitted to your faculty.", true);
      }
      else if (data.status === 'FAILED') lockMission('failed');
      else setStatus(data.error || 'Unable to check matches.');
      updateControls();
      return;
    }
    lives = data.lives_remaining;
    livesEl.textContent = lives;
    leftButtons.forEach(button => {
      const correct = Boolean(data.results[button.dataset.leftId]);
      button.classList.remove('is-wrong', 'is-correct');
      button.classList.add(correct ? 'is-correct' : 'is-wrong');
      const rightText = pairs[button.dataset.leftId];
      const right = rightText ? rightButton(rightText) : null;
      if (right) {
        right.classList.remove('is-wrong', 'is-correct');
        right.classList.add(correct ? 'is-correct' : 'is-wrong');
      }
    });
    if (data.submitted || data.timed_out) {
      showSubmittedOverlay(data.message, Boolean(data.timed_out));
      setStatus(data.message);
    } else if (data.completed) {
      if (timer) clearInterval(timer);
      lockMission('completed', data.message);
      setStatus(data.message);
    } else if (data.status === 'FAILED') {
      if (timer) clearInterval(timer);
      lockMission('failed');
    } else {
      setStatus(data.message);
    }
    updateControls();
  });

  leftButtons.forEach(button => {
    button.addEventListener('pointerdown', event => {
      if (locked || !active) return;
      dragLeft = button;
      button.setPointerCapture(event.pointerId);
    });
    button.addEventListener('pointermove', event => {
      if (!dragLeft || dragLeft !== button) return;
      const boardRect = board.getBoundingClientRect();
      const rect = button.getBoundingClientRect();
      const x1 = rect.right - boardRect.left;
      const y1 = rect.top + rect.height / 2 - boardRect.top;
      const x2 = event.clientX - boardRect.left;
      const y2 = event.clientY - boardRect.top;
      temporaryLine = `<path d="M ${x1} ${y1} C ${x1 + 40} ${y1}, ${x2 - 40} ${y2}, ${x2} ${y2}" fill="none" stroke="#c29cff" stroke-width="3" stroke-dasharray="8 8"/>`;
      drawLines();
    });
    button.addEventListener('pointerup', event => {
      if (!dragLeft) return;
      const drop = document.elementFromPoint(event.clientX, event.clientY);
      const right = drop ? drop.closest('.matching-right') : null;
      if (right) {
        pairs[button.dataset.leftId] = right.dataset.rightText;
        rightUsage[right.dataset.rightText] = button.dataset.leftId;
        refresh();
        queueSaveAnswers();
        setStatus('Paired. Drag or tap another term.');
      }
      dragLeft = null;
      temporaryLine = null;
      drawLines();
    });
  });

  window.addEventListener('resize', () => requestAnimationFrame(drawLines));
  if (typeof ResizeObserver !== 'undefined') {
    new ResizeObserver(() => requestAnimationFrame(drawLines)).observe(board);
  }
  timeEl.textContent = formatTime(remaining);
  livesEl.textContent = lives;
  if (config.dataset.timedOut === '1') {
    showSubmittedOverlay("Time's up! Your answered questions were recorded and submitted to your faculty.", true);
  } else if (config.dataset.completed === '1') {
    startBtn.textContent = 'Start Practice';
  }
  if (overlay.classList.contains('is-visible')) {
    active = false;
  } else {
    active = true;
    startTimer();
  }
  refresh();
})();
