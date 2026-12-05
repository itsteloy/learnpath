(function () {
  const configEl = document.getElementById('phaser-config');
  const arena = document.querySelector('[data-phaser-game]');
  const stage = arena && arena.querySelector('[data-phaser-stage]');
  const dataEl = document.getElementById('phaser-game-data');
  if (!configEl || !arena || !stage || !dataEl || !window.Phaser) return;

  const gameData = JSON.parse(dataEl.textContent);
  const scrambleWords = gameData.type === 'WORD_SCRAMBLE'
    ? (Array.isArray(gameData.words) ? gameData.words : [{
      id: 'word-1',
      hint: gameData.hint || '',
      letters: gameData.letters || [],
    }])
    : [];
  const statusEl = arena.querySelector('[data-game-status]');
  const overlay = arena.querySelector('[data-game-overlay]');
  const startButton = arena.querySelector('[data-game-start]');
  const startError = arena.querySelector('[data-game-start-error]');
  const overlayTitle = arena.querySelector('[data-game-overlay-title]');
  const overlayCopy = arena.querySelector('[data-game-overlay-copy]');
  const submittedCopy = arena.querySelector('[data-game-submitted-copy]');
  const returnButton = arena.querySelector('[data-game-return]');
  const resetButton = arena.querySelector('[data-game-reset]');
  const submitButton = arena.querySelector('[data-game-submit]');
  const livesEl = arena.querySelector('[data-game-lives]');
  const timeEl = arena.querySelector('[data-game-time]');
  let remaining = Number.parseInt(configEl.dataset.remaining, 10) || 600;
  let lives = Number.parseInt(configEl.dataset.lives, 10) || 5;
  let resetUsed = configEl.dataset.resetUsed === '1';
  let active = configEl.dataset.active === '1';
  let locked = false;
  let busy = false;
  let timer = null;
  let scene = null;

  const state = {
    answerSlots: scrambleWords.map((word) => word.letters.map(() => null)),
    assignments: {},
    currentItem: 0,
    currentWord: 0,
    choice: '',
    resultMarks: {},
  };

  function csrfToken() {
    const field = configEl.querySelector('input[name="csrfmiddlewaretoken"]');
    return field ? field.value : '';
  }

  function formatTime(seconds) {
    const safe = Math.max(0, seconds);
    return `${String(Math.floor(safe / 60)).padStart(2, '0')}:${String(safe % 60).padStart(2, '0')}`;
  }

  function setStatus(message) {
    statusEl.textContent = message;
  }

  function canInteract() {
    return active && !locked && !busy;
  }

  function answerPayload() {
    if (gameData.type === 'WORD_SCRAMBLE') {
      const answers = {};
      scrambleWords.forEach((word, wordIndex) => {
        answers[word.id] = state.answerSlots[wordIndex]
          .map((index) => index === null ? '' : word.letters[index])
          .join('');
      });
      return { answers };
    }
    if (gameData.type === 'CATEGORIZATION') {
      return { assignments: state.assignments };
    }
    return { choice: state.choice };
  }

  function isAnswerReady() {
    if (gameData.type === 'WORD_SCRAMBLE') {
      return scrambleWords.length > 0 && state.answerSlots.every(
        (slots) => slots.length > 0 && slots.every((value) => value !== null),
      );
    }
    if (gameData.type === 'CATEGORIZATION') {
      return gameData.items.length > 0 && gameData.items.every((item) => Boolean(state.assignments[item.id]));
    }
    return Boolean(state.choice);
  }

  function updateControls() {
    submitButton.disabled = !canInteract() || !isAnswerReady();
    resetButton.disabled = !active || locked || busy || resetUsed;
    resetButton.textContent = resetUsed ? 'Reset used' : 'Reset (1 left)';
    livesEl.textContent = String(lives);
    timeEl.textContent = formatTime(remaining);
  }

  function startTimer() {
    if (timer) window.clearInterval(timer);
    timer = window.setInterval(() => {
      remaining = Math.max(0, remaining - 1);
      updateControls();
      if (remaining === 0) {
        window.clearInterval(timer);
        locked = true;
        setStatus("Time's up. The mission has ended.");
        updateControls();
        if (scene) scene.drawBoard();
      }
    }, 1000);
  }

  function resetBoard() {
    state.answerSlots = scrambleWords.map((word) => word.letters.map(() => null));
    state.assignments = {};
    state.currentItem = 0;
    state.currentWord = 0;
    state.choice = '';
    state.resultMarks = {};
    if (scene) scene.drawBoard();
    updateControls();
  }

  function assignCategory(itemId, category) {
    if (!canInteract()) return;
    state.assignments[itemId] = category;
    state.resultMarks[itemId] = undefined;
    const next = gameData.items.findIndex((item) => !state.assignments[item.id]);
    if (next !== -1) state.currentItem = next;
    if (scene) scene.drawBoard();
    updateControls();
    setStatus('Category saved. Keep sorting, then submit your answers.');
  }

  function makeGameScene() {
    return class ActivityScene extends Phaser.Scene {
      constructor() {
        super({ key: 'activity' });
      }

      create() {
        scene = this;
        this.boardObjects = [];
        this.slotCenters = [];
        this.categoryBounds = [];
        this.input.on('dragstart', (_pointer, object) => {
          if (!canInteract()) return;
          this.children.bringToTop(object);
          object.setAlpha(0.75);
          if (object.getData('kind') === 'letter' && object.getData('slot') !== null) {
            state.answerSlots[state.currentWord][object.getData('slot')] = null;
            object.setData('originSlot', object.getData('slot'));
            object.setData('slot', null);
          }
          if (object.getData('kind') === 'letter') {
            const word = scrambleWords[state.currentWord];
            if (word) state.resultMarks[word.id] = undefined;
          }
        });
        this.input.on('drag', (_pointer, object, dragX, dragY) => {
          if (canInteract()) object.setPosition(dragX, dragY);
        });
        this.input.on('dragend', (pointer, object) => {
          object.setAlpha(1);
          if (!canInteract()) {
            this.drawBoard();
            return;
          }
          const kind = object.getData('kind');
          if (kind === 'letter') this.finishLetterDrag(pointer, object);
          if (kind === 'category-item') this.finishCategoryDrag(pointer, object);
          this.drawBoard();
          updateControls();
        });
        this.scale.on('resize', () => this.drawBoard());
        this.drawBoard();
      }

      finishLetterDrag(pointer, object) {
        const answerSlots = state.answerSlots[state.currentWord];
        const index = object.getData('letterIndex');
        const origin = object.getData('originSlot');
        let closest = -1;
        let distance = Number.POSITIVE_INFINITY;
        this.slotCenters.forEach((slot, slotIndex) => {
          if (answerSlots[slotIndex] !== null) return;
          const currentDistance = Phaser.Math.Distance.Between(pointer.x, pointer.y, slot.x, slot.y);
          if (currentDistance < distance) {
            distance = currentDistance;
            closest = slotIndex;
          }
        });
        if (closest !== -1 && distance < 75) {
          answerSlots[closest] = index;
          setStatus('Tile placed. Arrange every tile before submitting.');
        } else if (origin !== undefined && origin !== null) {
          answerSlots[origin] = index;
        }
      }

      finishCategoryDrag(pointer, object) {
        const bounds = this.categoryBounds.find((bound) =>
          Phaser.Geom.Rectangle.Contains(bound.rect, pointer.x, pointer.y));
        if (bounds) assignCategory(object.getData('itemId'), bounds.category);
      }

      drawBoard() {
        if (!this.add || !this.scale) return;
        this.boardObjects.forEach((object) => object.destroy());
        this.boardObjects = [];
        this.slotCenters = [];
        this.categoryBounds = [];
        const width = this.scale.width;
        const height = this.scale.height;
        const addText = (text, x, y, size, color, options) => {
          const object = this.add.text(x, y, text, Object.assign({
            fontFamily: 'Arial, sans-serif',
            fontSize: `${size}px`,
            color: color || '#ffffff',
            align: 'center',
            wordWrap: { width: Math.max(120, width - 48), useAdvancedWrap: true },
          }, options || {})).setOrigin(0.5);
          this.boardObjects.push(object);
          return object;
        };
        const addBox = (x, y, boxWidth, boxHeight, fill, stroke) => {
          const object = this.add.rectangle(x, y, boxWidth, boxHeight, fill, 1)
            .setStrokeStyle(2, stroke || 0x665b85)
            .setOrigin(0.5);
          this.boardObjects.push(object);
          return object;
        };
        const addDraggable = (object) => {
          object.setInteractive({ useHandCursor: true });
          this.input.setDraggable(object);
        };
        const title = gameData.type === 'WORD_SCRAMBLE'
          ? 'DRAG LETTERS INTO THE SLOTS'
          : gameData.type === 'CATEGORIZATION'
            ? `SORT THE ITEMS · ${Object.keys(state.assignments).length}/${gameData.items.length}`
            : 'CHOOSE THE BEST RESPONSE';
        addText(title, width / 2, 34, Math.max(16, Math.min(24, width * 0.035)), '#d7c6ff', { fontStyle: 'bold' });
        if (gameData.type === 'WORD_SCRAMBLE') this.drawWordBoard(width, height, addText, addBox, addDraggable);
        else if (gameData.type === 'CATEGORIZATION') this.drawCategoryBoard(width, height, addText, addBox, addDraggable);
        else this.drawScenarioBoard(width, height, addText, addBox);
      }

      drawWordBoard(width, height, addText, addBox, addDraggable) {
        const wordIndex = state.currentWord;
        const word = scrambleWords[wordIndex];
        if (!word) return;
        const letters = word.letters;
        const answerSlots = state.answerSlots[wordIndex];
        const count = letters.length;
        const columns = Math.min(10, Math.max(4, Math.floor((width - 32) / 46)));
        const rows = Math.ceil(count / columns);
        const size = Math.max(27, Math.min(52, (width - 40) / columns - 6, (height - 160) / (rows * 2 + 1)));
        const step = size + 8;
        const startX = (width - (Math.min(columns, count) - 1) * step) / 2;
        addText(`WORD ${wordIndex + 1} OF ${scrambleWords.length}`, width / 2, 66, 14, '#d7c6ff', { fontStyle: 'bold' });
        if (word.hint) {
          addText(word.hint, width / 2, 91, Math.max(13, Math.min(17, width * 0.03)), '#c9c1d9');
        }
        const result = state.resultMarks[word.id];
        if (result !== undefined) {
          addText(result ? 'Correct!' : 'Try this word again.', width / 2, 112, 13, result ? '#50d890' : '#ff9aa8');
        }
        const slotStartY = 132;
        const trayStartY = Math.max(slotStartY + rows * step + 48, height - rows * step - 38);
        letters.forEach((_letter, index) => {
          const slotX = startX + (index % columns) * step;
          const slotY = slotStartY + Math.floor(index / columns) * step;
          this.slotCenters.push({ x: slotX, y: slotY });
          addBox(slotX, slotY, size, size, 0x211d32, 0x655b7e, 10);
          const tileIndex = answerSlots[index];
          if (tileIndex !== null) this.drawLetterTile(tileIndex, slotX, slotY, size, addBox, addText, addDraggable, index);
        });
        addText('LETTER TILES', width / 2, trayStartY - step, Math.max(12, size * 0.35), '#aaa2be', { fontStyle: 'bold' });
        const inTray = letters.map((_letter, index) => index).filter((index) => !answerSlots.includes(index));
        inTray.forEach((tileIndex, trayIndex) => {
          const x = startX + (trayIndex % columns) * step;
          const y = trayStartY + Math.floor(trayIndex / columns) * step;
          this.drawLetterTile(tileIndex, x, y, size, addBox, addText, addDraggable, null);
        });
        if (scrambleWords.length > 1) {
          const navY = height - 24;
          const previous = this.add.text(width * 0.2, navY, '‹ Previous word', {
            fontFamily: 'Arial, sans-serif',
            fontSize: '15px',
            color: wordIndex > 0 ? '#d7c6ff' : '#756d85',
          }).setOrigin(0.5).setInteractive({ useHandCursor: wordIndex > 0 });
          const next = this.add.text(width * 0.8, navY, 'Next word ›', {
            fontFamily: 'Arial, sans-serif',
            fontSize: '15px',
            color: wordIndex < scrambleWords.length - 1 ? '#d7c6ff' : '#756d85',
          }).setOrigin(0.5).setInteractive({ useHandCursor: wordIndex < scrambleWords.length - 1 });
          previous.on('pointerup', () => {
            if (canInteract() && state.currentWord > 0) {
              state.currentWord -= 1;
              this.drawBoard();
            }
          });
          next.on('pointerup', () => {
            if (canInteract() && state.currentWord < scrambleWords.length - 1) {
              state.currentWord += 1;
              this.drawBoard();
            }
          });
          this.boardObjects.push(previous, next);
        }
      }

      drawLetterTile(tileIndex, x, y, size, addBox, addText, addDraggable, slot) {
        const letterText = scrambleWords[state.currentWord].letters[tileIndex];
        const tile = addBox(x, y, size, size, 0x6d4bd0, 0xc3a7ff, 10);
        tile.setData('kind', 'letter');
        tile.setData('letterIndex', tileIndex);
        tile.setData('slot', slot);
        addDraggable(tile);
        const letter = addText(letterText, x, y, size * 0.48, '#ffffff', { fontStyle: 'bold' });
        letter.setDepth(tile.depth + 1);
      }

      drawCategoryBoard(width, height, addText, addBox, addDraggable) {
        addText('Drag the current item onto a category', width / 2, 70, Math.max(13, Math.min(18, width * 0.03)), '#c9c1d9');
        const categories = gameData.categories;
        const columns = Math.min(3, categories.length);
        const gap = 8;
        const boxWidth = Math.min(220, (width - 36 - gap * (columns - 1)) / columns);
        const categoryRows = Math.ceil(categories.length / columns);
        const boxHeight = Math.min(62, Math.max(42, (height * 0.22) / categoryRows));
        const totalWidth = columns * boxWidth + (columns - 1) * gap;
        const left = (width - totalWidth) / 2 + boxWidth / 2;
        categories.forEach((category, index) => {
          const x = left + (index % columns) * (boxWidth + gap);
          const y = 130 + Math.floor(index / columns) * (boxHeight + 10);
          const box = addBox(x, y, boxWidth, boxHeight, 0x29233e, 0x9775e8, 12);
          const categoryText = addText(category, x, y, Math.max(12, Math.min(17, boxWidth * 0.09)), '#ffffff', { fontStyle: 'bold' });
          categoryText.setDepth(box.depth + 1);
          this.categoryBounds.push({ category, rect: new Phaser.Geom.Rectangle(x - boxWidth / 2, y - boxHeight / 2, boxWidth, boxHeight) });
          box.setInteractive({ useHandCursor: true });
        });
        const item = gameData.items[state.currentItem];
        if (!item) return;
        const itemY = height * 0.61;
        const itemWidth = Math.min(width - 48, 520);
        const itemBox = addBox(width / 2, itemY, itemWidth, Math.max(68, height * 0.16), 0x6d4bd0, 0xc3a7ff, 14);
        itemBox.setData('kind', 'category-item');
        itemBox.setData('itemId', item.id);
        addDraggable(itemBox);
        const itemText = addText(item.text, width / 2, itemY, Math.max(18, Math.min(25, width * 0.05)), '#ffffff', { fontStyle: 'bold' });
        itemText.setDepth(itemBox.depth + 1);
        itemText.setData('kind', 'category-item');
        itemText.setData('itemId', item.id);
        addDraggable(itemText);
        const result = state.resultMarks[item.id];
        const itemHint = result === true
          ? 'Correct category.'
          : result === false
            ? 'Not quite. Change the category and submit again.'
            : state.assignments[item.id]
              ? `Currently sorted as: ${state.assignments[item.id]}`
              : 'Drag this item into a category bin';
        const selected = this.add.text(width / 2, itemY + height * 0.14, itemHint, {
          fontFamily: 'Arial, sans-serif', fontSize: '13px', color: '#aaa2be', align: 'center',
        }).setOrigin(0.5);
        this.boardObjects.push(selected);
        const navY = height - 34;
        const previous = this.add.text(width * 0.2, navY, '‹ Previous', { fontFamily: 'Arial, sans-serif', fontSize: '16px', color: '#d7c6ff' }).setOrigin(0.5).setInteractive({ useHandCursor: true });
        const next = this.add.text(width * 0.8, navY, 'Next ›', { fontFamily: 'Arial, sans-serif', fontSize: '16px', color: '#d7c6ff' }).setOrigin(0.5).setInteractive({ useHandCursor: true });
        previous.on('pointerup', () => { if (canInteract()) { state.currentItem = (state.currentItem - 1 + gameData.items.length) % gameData.items.length; this.drawBoard(); } });
        next.on('pointerup', () => { if (canInteract()) { state.currentItem = (state.currentItem + 1) % gameData.items.length; this.drawBoard(); } });
        this.boardObjects.push(previous, next);
      }

      drawScenarioBoard(width, height, addText, addBox) {
        addText(gameData.scenario, width / 2, height * 0.16, Math.max(16, Math.min(23, width * 0.04)), '#ffffff', { fontStyle: 'bold' });
        addText(gameData.question, width / 2, height * 0.35, Math.max(14, Math.min(19, width * 0.032)), '#c9c1d9');
        const options = gameData.options;
        const columns = width < 600 ? 1 : 2;
        const boxWidth = Math.min(width - 48, (width - 56) / columns);
        const rows = Math.ceil(options.length / columns);
        const rowGap = 8;
        const boxHeight = Math.min(78, Math.max(46, (height * 0.42 - rowGap * (rows - 1)) / rows));
        const gapX = 12;
        const totalWidth = columns * boxWidth + (columns - 1) * gapX;
        const startX = (width - totalWidth) / 2 + boxWidth / 2;
        const startY = height * 0.51;
        options.forEach((option, index) => {
          const x = startX + (index % columns) * (boxWidth + gapX);
          const y = startY + Math.floor(index / columns) * (boxHeight + rowGap);
          const selected = state.choice === option.id;
          const box = addBox(x, y, boxWidth, boxHeight, selected ? 0x4c358e : 0x29233e, selected ? 0xc3a7ff : 0x655b7e, 12)
            .setInteractive({ useHandCursor: true });
          box.on('pointerup', () => {
            if (!canInteract()) return;
            state.choice = option.id;
            state.resultMarks.choice = undefined;
            this.drawBoard();
            updateControls();
            setStatus('Answer selected. Submit when ready.');
          });
          addText(`${option.id}. ${option.text}`, x, y, Math.max(13, Math.min(18, width * 0.03)), '#ffffff');
        });
      }
    };
  }

  const game = new Phaser.Game({
    type: Phaser.CANVAS,
    parent: stage,
    width: Math.max(320, stage.clientWidth),
    height: Math.max(480, stage.clientHeight),
    backgroundColor: '#171426',
    scale: { mode: Phaser.Scale.RESIZE, autoCenter: Phaser.Scale.CENTER_BOTH },
    scene: makeGameScene(),
  });

  startButton.addEventListener('click', async () => {
    startError.textContent = '';
    startButton.disabled = true;
    try {
      const response = await fetch(configEl.dataset.startUrl, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'X-CSRFToken': csrfToken(), 'X-Requested-With': 'XMLHttpRequest' },
      });
      const data = await response.json();
      if (!response.ok || !data.ok) {
        if (data.error === 'already_submitted') {
          window.location.replace(configEl.dataset.backUrl);
          return;
        }
        throw new Error('Unable to start this game. Please reload and try again.');
      }
      remaining = data.remaining_seconds;
      lives = data.lives_remaining;
      resetUsed = data.reset_used;
      active = true;
      locked = false;
      overlay.classList.remove('is-visible');
      resetBoard();
      updateControls();
      startTimer();
      setStatus(data.resume ? 'Mission resumed. Complete the challenge and submit your answers.' : 'Mission started. Good luck!');
    } catch (error) {
      startError.textContent = error instanceof Error ? error.message : 'Unable to start this game.';
      startButton.disabled = false;
    }
  });

  resetButton.addEventListener('click', async () => {
    if (!active || locked || resetUsed || busy) return;
    busy = true;
    updateControls();
    try {
      const response = await fetch(configEl.dataset.resetUrl, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'X-CSRFToken': csrfToken(), 'X-Requested-With': 'XMLHttpRequest' },
      });
      const data = await response.json();
      if (!response.ok || !data.ok) {
        if (data.error === 'already_submitted') {
          window.location.replace(configEl.dataset.backUrl);
          return;
        }
        throw new Error(data.error === 'reset_already_used' ? 'Your one reset has already been used.' : 'Unable to reset the game.');
      }
      resetUsed = true;
      resetBoard();
      setStatus('Game reset. Your one reset has been used.');
    } catch (error) {
      setStatus(error instanceof Error ? error.message : 'Unable to reset the game.');
    } finally {
      busy = false;
      updateControls();
    }
  });

  submitButton.addEventListener('click', async () => {
    if (!canInteract() || !isAnswerReady()) return;
    busy = true;
    updateControls();
    try {
      const response = await fetch(configEl.dataset.submitUrl, {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': csrfToken(),
          'X-Requested-With': 'XMLHttpRequest',
        },
        body: JSON.stringify(answerPayload()),
      });
      const data = await response.json();
      if (!response.ok || !data.ok) {
        if (data.error === 'already_submitted') {
          window.location.replace(configEl.dataset.backUrl);
          return;
        }
        if (data.error === 'expired') {
          locked = true;
          remaining = 0;
        }
        throw new Error(data.error === 'out_of_lives' ? 'No lives remain. This mission has ended.' : data.error === 'expired' ? "Time's up. This mission has ended." : 'Unable to submit answers. Please try again.');
      }
      lives = data.lives_remaining;
      if (data.completed) {
        locked = true;
        if (timer) {
          window.clearInterval(timer);
          timer = null;
        }
        overlayTitle.textContent = 'Answers submitted';
        overlayCopy.classList.add('d-none');
        submittedCopy.classList.remove('d-none');
        startButton.classList.add('d-none');
        returnButton.classList.remove('d-none');
        overlay.classList.add('is-visible');
        setStatus(data.message);
        return;
      }
      if (data.status === 'FAILED') locked = true;
      state.resultMarks = data.results || {};
      if (scene) scene.drawBoard();
      setStatus(
        data.status === 'FAILED'
          ? `${data.message} No lives remain; the mission has ended.`
          : data.message,
      );
    } catch (error) {
      setStatus(error instanceof Error ? error.message : 'Unable to submit answers.');
    } finally {
      busy = false;
      updateControls();
    }
  });

  if (active) {
    startTimer();
    setStatus('Mission in progress. Submit your answers when ready.');
  }
  updateControls();
  window.addEventListener('beforeunload', () => {
    if (timer) window.clearInterval(timer);
    game.destroy(true);
  }, { once: true });
})();
