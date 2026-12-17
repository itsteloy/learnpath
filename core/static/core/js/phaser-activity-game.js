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
    stemAnswers: {},
    placements: {},
    selectedLabel: '',
    currentItem: 0,
    currentWord: 0,
    choice: '',
    resultMarks: {},
  };

  function csrfToken() {
    const field = configEl.querySelector('input[name="csrfmiddlewaretoken"]');
    return field ? field.value : '';
  }

  let saveChain = Promise.resolve();
  let lastSavedSnapshot = null;
  let autoSaveSuppressed = false;
  let timeUpHandled = false;

  function queueSaveAnswers(force) {
    const saveUrl = configEl.dataset.saveUrl;
    if (!saveUrl || autoSaveSuppressed || (!active && !force) || (locked && !force)) return saveChain;
    const snapshot = JSON.stringify(answerPayload());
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
    if (timer) {
      window.clearInterval(timer);
      timer = null;
    }
    locked = true;
    active = false;
    overlayTitle.textContent = timedOut ? "Time's Up" : 'Answers submitted';
    overlayCopy.classList.add('d-none');
    submittedCopy.classList.remove('d-none');
    if (message) submittedCopy.textContent = message;
    startButton.classList.add('d-none');
    returnButton.classList.remove('d-none');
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
      const response = await fetch(configEl.dataset.submitUrl, {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': csrfToken(),
          'X-Requested-With': 'XMLHttpRequest',
        },
        body: JSON.stringify({ ...answerPayload(), timed_out: true }),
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
    setStatus("Time's up. Your answered questions have been recorded.");
    updateControls();
    if (scene) scene.drawBoard();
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
    if (gameData.type === 'SCIENTIFIC_CLASSIFICATION') {
      return { assignments: state.assignments };
    }
    if (gameData.type === 'LABEL_DIAGRAM') {
      return { placements: state.placements };
    }
    if (gameData.type === 'EQUATION_PUZZLE'
      || gameData.type === 'NUMBER_PATTERN'
      || gameData.type === 'GRAPH_INTERPRETATION') {
      return { answers: state.stemAnswers };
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
    if (gameData.type === 'SCIENTIFIC_CLASSIFICATION') {
      return gameData.items.length > 0 && gameData.items.every((item) => Boolean(state.assignments[item.id]));
    }
    if (gameData.type === 'LABEL_DIAGRAM') {
      return gameData.targets.length > 0 && gameData.targets.every((target) => Boolean(state.placements[target.id]));
    }
    if (gameData.type === 'EQUATION_PUZZLE'
      || gameData.type === 'NUMBER_PATTERN'
      || gameData.type === 'GRAPH_INTERPRETATION') {
      const items = gameData.questions || [];
      return items.length > 0 && items.every((item) => Boolean(state.stemAnswers[item.id]));
    }
    return Boolean(state.choice);
  }

  function updateControls() {
    submitButton.disabled = !canInteract() || !isAnswerReady();
    resetButton.disabled = !active || locked || busy || resetUsed;
    resetButton.textContent = resetUsed ? 'Reset used' : 'Reset (1 left)';
    livesEl.textContent = String(lives);
    timeEl.textContent = formatTime(remaining);
    // Most answer mutations funnel through here; the snapshot dedupe inside
    // queueSaveAnswers keeps timer ticks and navigation from re-posting.
    queueSaveAnswers();
  }

  function startTimer() {
    if (timer) window.clearInterval(timer);
    timer = window.setInterval(() => {
      remaining = Math.max(0, remaining - 1);
      updateControls();
      if (remaining === 0) {
        window.clearInterval(timer);
        timer = null;
        handleTimeUp();
      }
    }, 1000);
  }

  function resetBoard() {
    state.answerSlots = scrambleWords.map((word) => word.letters.map(() => null));
    state.assignments = {};
    state.stemAnswers = {};
    state.placements = {};
    state.selectedLabel = '';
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
        this.patternSlotBounds = null;
        this.patternTrayBounds = null;
        this.input.on('dragstart', (_pointer, object) => {
          if (!canInteract()) return;
          this.children.bringToTop(object);
          object.setAlpha(0.75);
          object.setData('wasDragged', true);
          if (object.getData('kind') === 'pattern-choice') {
            object.setData('originAnswer', state.stemAnswers[object.getData('questionId')] || '');
            if (object.getData('fromSlot')) {
              delete state.stemAnswers[object.getData('questionId')];
            }
          }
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
          if (kind === 'pattern-choice') this.finishPatternChoice(pointer, object);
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

      finishPatternChoice(pointer, object) {
        const questionId = object.getData('questionId');
        const droppedOnSlot = this.patternSlotBounds
          && Phaser.Geom.Rectangle.Contains(this.patternSlotBounds, pointer.x, pointer.y);
        const droppedInTray = this.patternTrayBounds
          && Phaser.Geom.Rectangle.Contains(this.patternTrayBounds, pointer.x, pointer.y);
        if (droppedOnSlot) {
          state.stemAnswers[questionId] = object.getData('choice');
          setStatus('Answer placed! You can change it before submitting.');
          return;
        }
        if (object.getData('fromSlot') && droppedInTray) {
          delete state.stemAnswers[questionId];
          setStatus('Answer removed. Drag a tile into the answer slot.');
          return;
        }
        if (object.getData('originAnswer')) {
          state.stemAnswers[questionId] = object.getData('originAnswer');
        }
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
            : gameData.type === 'SCIENTIFIC_CLASSIFICATION'
              ? `CLASSIFY THE ITEMS · ${Object.keys(state.assignments).length}/${gameData.items.length}`
            : ['EQUATION_PUZZLE', 'NUMBER_PATTERN', 'GRAPH_INTERPRETATION'].includes(gameData.type)
              ? 'CHOOSE YOUR ANSWERS'
            : gameData.type === 'LABEL_DIAGRAM'
              ? 'LABEL THE DIAGRAM'
            : 'CHOOSE THE BEST RESPONSE';
        if (gameData.type !== 'GRAPH_INTERPRETATION') {
          addText(title, width / 2, 34, Math.max(16, Math.min(24, width * 0.035)), '#d7c6ff', { fontStyle: 'bold' });
        }
        if (gameData.type === 'WORD_SCRAMBLE') this.drawWordBoard(width, height, addText, addBox, addDraggable);
        else if (gameData.type === 'CATEGORIZATION') this.drawCategoryBoard(width, height, addText, addBox, addDraggable);
        else if (gameData.type === 'SCIENTIFIC_CLASSIFICATION') this.drawCategoryBoard(width, height, addText, addBox, addDraggable);
        else if (gameData.type === 'LABEL_DIAGRAM') this.drawLabelBoard(width, height, addText, addBox);
        else if (['EQUATION_PUZZLE', 'NUMBER_PATTERN', 'GRAPH_INTERPRETATION'].includes(gameData.type)) this.drawStemQuestionBoard(width, height, addText, addBox);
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

      drawStemQuestionBoard(width, height, addText, addBox) {
        const questions = gameData.questions || [];
        if (!questions.length) return;
        const question = questions[state.currentItem];
        if (gameData.type === 'NUMBER_PATTERN') {
          this.drawNumberPatternBoard(width, height, question, addText, addBox, width < 600);
          return;
        }
        if (gameData.type === 'GRAPH_INTERPRETATION') {
          this.drawGraphQuestionBoard(width, height, question, addText, addBox, width < 600);
          return;
        }
        const prompt = gameData.type === 'NUMBER_PATTERN'
          ? `${question.sequence} — Missing position: ${question.missing_position}`
          : question.prompt;
        addText(prompt, width / 2, 82, Math.max(14, Math.min(21, width * 0.035)), '#ffffff', { fontStyle: 'bold' });
        let choices = question.choices || [];
        if (!choices.length) {
          choices = ['Enter answer'];
        }
        const columns = width < 600 ? 1 : 2;
        const boxWidth = Math.min(width - 48, (width - 56) / columns);
        const boxHeight = 58;
        choices.forEach((choice, index) => {
          const x = (width - (columns * boxWidth + (columns - 1) * 12)) / 2 + boxWidth / 2 + (index % columns) * (boxWidth + 12);
          const y = 210 + Math.floor(index / columns) * 68;
          const selected = state.stemAnswers[question.id] === choice;
          const box = addBox(x, y, boxWidth, boxHeight, selected ? 0x4c358e : 0x29233e, selected ? 0xc3a7ff : 0x655b7e, 12)
            .setInteractive({ useHandCursor: true });
          box.on('pointerup', () => {
            if (!canInteract()) return;
            if (choice === 'Enter answer') {
              const entered = window.prompt('Enter your answer');
              if (entered !== null && entered.trim()) state.stemAnswers[question.id] = entered.trim();
            } else {
              state.stemAnswers[question.id] = choice;
            }
            this.drawBoard();
            updateControls();
          });
          addText(choice, x, y, 15, '#ffffff');
        });
        const navY = height - 34;
        const previous = this.add.text(width * 0.2, navY, '‹ Previous', { fontFamily: 'Arial, sans-serif', fontSize: '16px', color: '#d7c6ff' }).setOrigin(0.5).setInteractive({ useHandCursor: true });
        const next = this.add.text(width * 0.8, navY, 'Next ›', { fontFamily: 'Arial, sans-serif', fontSize: '16px', color: '#d7c6ff' }).setOrigin(0.5).setInteractive({ useHandCursor: true });
        previous.on('pointerup', () => { if (canInteract()) { state.currentItem = (state.currentItem - 1 + questions.length) % questions.length; this.drawBoard(); } });
        next.on('pointerup', () => { if (canInteract()) { state.currentItem = (state.currentItem + 1) % questions.length; this.drawBoard(); } });
        this.boardObjects.push(previous, next);
      }

      drawGraphQuestionBoard(width, height, question, addText, addBox, compact) {
        const questions = gameData.questions || [];
        const data = (gameData.dataset || [])
          .map((point) => ({ x: String(point.x), y: Number.parseFloat(point.y) }))
          .filter((point) => Number.isFinite(point.y));
        if (!data.length) {
          addText('This graph has no numeric data to display.', width / 2, height / 2, 16, '#ffb2b2');
          return;
        }

        addText(`QUESTION ${state.currentItem + 1} OF ${questions.length}`, width / 2, 34, 13, '#d7c6ff', { fontStyle: 'bold' });
        addText(gameData.title || 'Graph Interpretation', width / 2, 57, compact ? 15 : 17, '#ffffff', { fontStyle: 'bold' });

        const plotLeft = compact ? 56 : 72;
        const plotRight = width - (compact ? 18 : 32);
        const plotTop = 90;
        const plotBottom = compact ? 330 : 350;
        const plotWidth = plotRight - plotLeft;
        const plotHeight = plotBottom - plotTop;
        const yValues = data.map((point) => point.y);
        const minValue = Math.min(0, ...yValues);
        let maxValue = Math.max(0, ...yValues);
        if (minValue === maxValue) maxValue = minValue + 1;
        const yFor = (value) => plotBottom - ((value - minValue) / (maxValue - minValue)) * plotHeight;
        const xFor = (index) => data.length === 1
          ? plotLeft + plotWidth / 2
          : plotLeft + (index / (data.length - 1)) * plotWidth;
        const graph = this.add.graphics();
        graph.lineStyle(1, 0x4c4560, 0.8);
        for (let tick = 0; tick <= 4; tick += 1) {
          const value = minValue + ((maxValue - minValue) * tick / 4);
          const y = yFor(value);
          graph.beginPath();
          graph.moveTo(plotLeft, y);
          graph.lineTo(plotRight, y);
          graph.strokePath();
          addText(Number(value.toFixed(2)).toString(), plotLeft - 27, y, compact ? 9 : 11, '#aaa2be');
        }
        graph.lineStyle(2, 0x9686b8, 1);
        graph.beginPath();
        graph.moveTo(plotLeft, plotTop);
        graph.lineTo(plotLeft, plotBottom);
        graph.lineTo(plotRight, plotBottom);
        graph.strokePath();

        const graphType = String(gameData.graph_type || 'LINE').toUpperCase();
        if (graphType === 'BAR') {
          const slotWidth = plotWidth / data.length;
          const zeroY = yFor(0);
          data.forEach((point, index) => {
            const x = data.length === 1
              ? plotLeft + plotWidth / 2
              : plotLeft + slotWidth * (index + 0.5);
            const y = yFor(point.y);
            const barWidth = Math.max(8, Math.min(42, slotWidth * 0.62));
            const bar = this.add.rectangle(
              x,
              (y + zeroY) / 2,
              barWidth,
              Math.max(2, Math.abs(zeroY - y)),
              0x55c7a2,
              0.95,
            ).setOrigin(0.5);
            this.boardObjects.push(bar);
          });
        } else {
          if (graphType === 'LINE' && data.length > 1) {
            graph.lineStyle(3, 0x55c7a2, 1);
            graph.beginPath();
            graph.moveTo(xFor(0), yFor(data[0].y));
            for (let index = 1; index < data.length; index += 1) {
              graph.lineTo(xFor(index), yFor(data[index].y));
            }
            graph.strokePath();
          }
          data.forEach((point, index) => {
            graph.fillStyle(0x71e5b6, 1);
            graph.fillCircle(xFor(index), yFor(point.y), compact ? 5 : 7);
          });
        }
        this.boardObjects.push(graph);

        const maxLabels = compact ? 4 : 7;
        const labelStep = Math.max(1, Math.ceil(data.length / maxLabels));
        data.forEach((point, index) => {
          if (index % labelStep !== 0 && index !== data.length - 1) return;
          const label = point.x.length > 10 ? `${point.x.slice(0, 9)}…` : point.x;
          const labelX = graphType === 'BAR'
            ? plotLeft + (plotWidth / data.length) * (index + 0.5)
            : xFor(index);
          addText(label, labelX, plotBottom + 13, compact ? 9 : 11, '#c9c1d9');
        });
        const xAxis = addText(gameData.x_label || 'X', (plotLeft + plotRight) / 2, plotBottom + 31, compact ? 10 : 12, '#d7c6ff');
        const yAxis = addText(gameData.y_label || 'Y', 17, (plotTop + plotBottom) / 2, compact ? 10 : 12, '#d7c6ff');
        yAxis.setAngle(-90);
        this.boardObjects.push(xAxis, yAxis);

        const promptY = plotBottom + 62;
        addText(question.question, width / 2, promptY, compact ? 13 : 15, '#ffffff', { fontStyle: 'bold' });
        const choices = question.choices && question.choices.length
          ? question.choices
          : ['Enter answer'];
        const columns = 2;
        const boxWidth = Math.min(width - 48, (width - 56) / columns);
        const boxHeight = compact ? 42 : 46;
        const gapY = 8;
        const startY = promptY + 45;
        choices.forEach((choice, index) => {
          const x = columns === 1
            ? width / 2
            : (width - (columns * boxWidth + 12)) / 2 + boxWidth / 2 + (index % columns) * (boxWidth + 12);
          const y = startY + Math.floor(index / columns) * (boxHeight + gapY);
          const selected = state.stemAnswers[question.id] === choice;
          const box = addBox(x, y, boxWidth, boxHeight, selected ? 0x4c358e : 0x29233e, selected ? 0xc3a7ff : 0x655b7e, 10)
            .setInteractive({ useHandCursor: true });
          box.on('pointerup', () => {
            if (!canInteract()) return;
            let answer = String(choice);
            if (choice === 'Enter answer') {
              const entered = window.prompt('Enter your graph interpretation answer');
              if (!entered || !entered.trim()) return;
              answer = entered.trim();
            }
            state.stemAnswers[question.id] = answer;
            this.drawBoard();
            updateControls();
            setStatus('Answer selected. Choose another option to change it.');
          });
          addText(String(choice), x, y, compact ? 12 : 14, '#ffffff');
        });
        const progressY = height - 58;
        const progressWidth = Math.min(width - 48, 360);
        addBox(width / 2, progressY, progressWidth, 9, 0x29233e, 0x655b7e, 6);
        const answered = questions.filter((item) => Boolean(state.stemAnswers[item.id])).length;
        if (answered) {
          const fillWidth = progressWidth * answered / questions.length;
          const progress = this.add.rectangle(
            (width - progressWidth) / 2 + fillWidth / 2,
            progressY,
            fillWidth,
            7,
            0x50d890,
            1,
          ).setOrigin(0.5);
          this.boardObjects.push(progress);
        }
        addText(`${answered}/${questions.length} answered`, width / 2, progressY + 15, 11, '#aaa2be');
        const navY = height - 17;
        const previous = this.add.text(width * 0.2, navY, '‹ Previous', { fontFamily: 'Arial, sans-serif', fontSize: '13px', color: '#d7c6ff' }).setOrigin(0.5).setInteractive({ useHandCursor: true });
        const next = this.add.text(width * 0.8, navY, 'Next ›', { fontFamily: 'Arial, sans-serif', fontSize: '13px', color: '#d7c6ff' }).setOrigin(0.5).setInteractive({ useHandCursor: true });
        previous.on('pointerup', () => { if (canInteract()) { state.currentItem = (state.currentItem - 1 + questions.length) % questions.length; this.drawBoard(); } });
        next.on('pointerup', () => { if (canInteract()) { state.currentItem = (state.currentItem + 1) % questions.length; this.drawBoard(); } });
        this.boardObjects.push(previous, next);
      }

      drawNumberPatternBoard(width, height, question, addText, addBox, compact) {
        const questions = gameData.questions || [];
        const choices = question.choices && question.choices.length
          ? question.choices
          : ['Enter answer'];
        const questionId = question.id;
        const selectedAnswer = state.stemAnswers[questionId] || '';
        const sequenceParts = String(question.sequence || '').split(/[,;]+/).map((part) => part.trim());
        const missingIndex = Math.max(0, Math.min(
          sequenceParts.length - 1,
          (Number.parseInt(question.missing_position, 10) || sequenceParts.length) - 1,
        ));
        const top = 138;
        const cellGap = 7;
        const cellWidth = Math.max(44, Math.min(82, (width - 32 - cellGap * Math.max(0, sequenceParts.length - 1)) / Math.max(1, sequenceParts.length)));
        const sequenceWidth = sequenceParts.length * cellWidth + Math.max(0, sequenceParts.length - 1) * cellGap;
        const startX = (width - sequenceWidth) / 2 + cellWidth / 2;
        const cellHeight = compact ? 48 : 56;
        const answerText = selectedAnswer || '?';

        addText(`QUESTION ${state.currentItem + 1} OF ${questions.length}`, width / 2, 60, 13, '#d7c6ff', { fontStyle: 'bold' });
        addText('Complete the sequence. Drag a number tile into the empty space.', width / 2, 82, compact ? 12 : 14, '#c9c1d9');
        sequenceParts.forEach((part, index) => {
          const x = startX + index * (cellWidth + cellGap);
          const isMissing = index === missingIndex;
          if (isMissing) {
            const slot = addBox(x, top, cellWidth, cellHeight, selectedAnswer ? 0x254338 : 0x211d32, selectedAnswer ? 0x50d890 : 0x8d7ab7, 12);
            this.patternSlotBounds = new Phaser.Geom.Rectangle(
              x - cellWidth / 2,
              top - cellHeight / 2,
              cellWidth,
              cellHeight,
            );
            slot.setInteractive({ useHandCursor: true });
            slot.on('pointerup', () => {
              if (!canInteract() || !state.stemAnswers[questionId]) return;
              delete state.stemAnswers[questionId];
              this.drawBoard();
              updateControls();
              setStatus('Answer cleared. Choose another tile.');
            });
            if (selectedAnswer) {
              const answerTile = addBox(x, top, cellWidth - 8, cellHeight - 8, 0x287a61, 0x71e5b6, 10);
              answerTile.setData('kind', 'pattern-choice');
              answerTile.setData('questionId', questionId);
              answerTile.setData('choice', selectedAnswer);
              answerTile.setData('fromSlot', true);
              answerTile.setInteractive({ useHandCursor: true });
              this.input.setDraggable(answerTile);
              addText(selectedAnswer, x, top, compact ? 17 : 20, '#ffffff', { fontStyle: 'bold' });
            } else {
              addText(answerText, x, top, compact ? 17 : 20, '#c9c1d9', { fontStyle: 'bold' });
            }
          } else {
            const box = addBox(x, top, cellWidth, cellHeight, 0x29233e, 0x655b7e, 12);
            addText(part || '—', x, top, compact ? 16 : 20, '#ffffff', { fontStyle: 'bold' });
          }
        });

        const trayY = compact ? 245 : 265;
        const columns = compact ? Math.min(3, Math.max(1, choices.length)) : Math.min(4, Math.max(1, choices.length));
        const tileGap = 10;
        const tileWidth = Math.min(100, (width - 40 - tileGap * (columns - 1)) / columns);
        const tileHeight = compact ? 50 : 58;
        const rows = Math.ceil(choices.length / columns);
        const trayWidth = columns * tileWidth + (columns - 1) * tileGap;
        const trayLeft = (width - trayWidth) / 2 + tileWidth / 2;
        this.patternTrayBounds = new Phaser.Geom.Rectangle(
          (width - trayWidth) / 2 - 8,
          trayY - tileHeight / 2 - 8,
          trayWidth + 16,
          rows * (tileHeight + tileGap),
        );
        addText('NUMBER TILES', width / 2, trayY - tileHeight / 2 - 24, 12, '#aaa2be', { fontStyle: 'bold' });
        choices.forEach((choice, index) => {
          const x = trayLeft + (index % columns) * (tileWidth + tileGap);
          const y = trayY + Math.floor(index / columns) * (tileHeight + tileGap);
          const isSelected = selectedAnswer === String(choice);
          const tile = addBox(x, y, tileWidth, tileHeight, isSelected ? 0x3c315e : 0x6d4bd0, isSelected ? 0xc3a7ff : 0xc3a7ff, 12);
          tile.setData('kind', 'pattern-choice');
          tile.setData('questionId', questionId);
          tile.setData('choice', String(choice));
          tile.setData('fromSlot', false);
          tile.setInteractive({ useHandCursor: true });
          if (choice !== 'Enter answer') this.input.setDraggable(tile);
          tile.on('pointerup', () => {
            if (!canInteract()) return;
            if (tile.getData('wasDragged')) {
              tile.setData('wasDragged', false);
              return;
            }
            if (choice === 'Enter answer') {
              const answer = window.prompt('Enter the missing number');
              if (!answer || !answer.trim()) return;
              state.stemAnswers[questionId] = answer.trim();
              this.drawBoard();
              updateControls();
              return;
            }
            state.stemAnswers[questionId] = String(choice);
            this.drawBoard();
            updateControls();
            setStatus('Great choice! Drag another tile onto the slot to change your answer.');
          });
          addText(String(choice), x, y, compact ? 17 : 19, '#ffffff', { fontStyle: 'bold' });
          tile.on('pointerover', () => tile.setStrokeStyle(3, 0x71e5b6));
          tile.on('pointerout', () => tile.setStrokeStyle(2, isSelected ? 0xc3a7ff : 0xc3a7ff));
        });

        const progressWidth = Math.min(width - 48, 360);
        const progressX = (width - progressWidth) / 2;
        const progressY = height - 68;
        const answered = Object.keys(state.stemAnswers).filter((id) =>
          questions.some((item) => item.id === id && state.stemAnswers[id]),
        ).length;
        addBox(width / 2, progressY, progressWidth, 10, 0x29233e, 0x655b7e, 6);
        if (answered) {
          const fillWidth = progressWidth * answered / questions.length;
          const progress = this.add.rectangle(
            progressX + fillWidth / 2,
            progressY,
            fillWidth,
            8,
            0x50d890,
            1,
          ).setOrigin(0.5);
          this.boardObjects.push(progress);
        }
        addText(`${answered}/${questions.length} answered`, width / 2, progressY + 18, 12, '#aaa2be');

        const navY = height - 28;
        const previous = this.add.text(width * 0.2, navY, '‹ Previous', { fontFamily: 'Arial, sans-serif', fontSize: '15px', color: '#d7c6ff' }).setOrigin(0.5).setInteractive({ useHandCursor: true });
        const next = this.add.text(width * 0.8, navY, 'Next ›', { fontFamily: 'Arial, sans-serif', fontSize: '15px', color: '#d7c6ff' }).setOrigin(0.5).setInteractive({ useHandCursor: true });
        previous.on('pointerup', () => { if (canInteract()) { state.currentItem = (state.currentItem - 1 + questions.length) % questions.length; this.drawBoard(); } });
        next.on('pointerup', () => { if (canInteract()) { state.currentItem = (state.currentItem + 1) % questions.length; this.drawBoard(); } });
        this.boardObjects.push(previous, next);
      }

      drawLabelBoard(width, height, addText, addBox) {
        const targets = gameData.targets || [];
        const labels = gameData.labels || [];
        if (!targets.length) return;
        const stageElement = document.querySelector('[data-phaser-stage]');
        if (stageElement && gameData.image_url) {
          stageElement.style.backgroundImage = `linear-gradient(rgba(23,20,38,.72), rgba(23,20,38,.72)), url("${gameData.image_url}")`;
          stageElement.style.backgroundSize = 'contain';
          stageElement.style.backgroundPosition = 'center';
          stageElement.style.backgroundRepeat = 'no-repeat';
        }
        addText('Select a label, then select its diagram target', width / 2, 64, 14, '#c9c1d9');
        targets.forEach((target, index) => {
          const x = target.x * width;
          const y = target.y * height;
          const selected = state.placements[target.id];
          const targetBox = addBox(x, y, 86, 42, selected ? 0x4c358e : 0x29233e, selected ? 0xc3a7ff : 0x655b7e, 10)
            .setInteractive({ useHandCursor: true });
          targetBox.on('pointerup', () => {
            if (!canInteract() || !state.selectedLabel) return;
            state.placements[target.id] = state.selectedLabel;
            this.drawBoard();
            updateControls();
          });
          addText(`Target ${index + 1}`, x, y, 12, '#ffffff');
        });
        labels.forEach((label, index) => {
          const x = 70 + (index % 3) * Math.min(150, (width - 140) / Math.max(1, Math.min(3, labels.length)));
          const y = height - 36 - Math.floor(index / 3) * 50;
          const labelBox = addBox(x, y, 62, 38, state.selectedLabel === label.id ? 0x6d4bd0 : 0x29233e, 0xc3a7ff, 10)
            .setInteractive({ useHandCursor: true });
          labelBox.on('pointerup', () => {
            if (!canInteract()) return;
            state.selectedLabel = label.id;
            this.drawBoard();
          });
          addText(label.label, x, y, 11, '#ffffff');
        });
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
      timeUpHandled = false;
      overlay.classList.remove('is-visible');
      // Suppress the auto-save while clearing the board so resuming a
      // session does not wipe answers already saved on the server.
      autoSaveSuppressed = true;
      resetBoard();
      updateControls();
      autoSaveSuppressed = false;
      lastSavedSnapshot = JSON.stringify(answerPayload());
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
    await queueSaveAnswers(true);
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
        if (data.timed_out || data.error === 'expired') {
          showSubmittedOverlay("Time's up! Your answered questions were recorded and submitted to your faculty.", true);
          return;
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
        overlayTitle.textContent = data.timed_out ? "Time's Up" : 'Answers submitted';
        overlayCopy.classList.add('d-none');
        submittedCopy.classList.remove('d-none');
        if (data.message) submittedCopy.textContent = data.message;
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
