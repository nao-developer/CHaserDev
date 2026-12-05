const boardElement = document.querySelector("#board");
const editorBoardElement = document.querySelector("#editor-board");
const messageElement = document.querySelector("#message");
const developmentModeButton = document.querySelector("#development-mode-button");
const battleModeButton = document.querySelector("#battle-mode-button");
const battleResultElement = document.querySelector("#battle-result");
const completedTurnsElement = document.querySelector("#completed-turns");
const remainingTurnsElement = document.querySelector("#remaining-turns");
const coolProgramNameElement = document.querySelector("#cool-program-name");
const coolItemsElement = document.querySelector("#cool-items");
const coolScoreElement = document.querySelector("#cool-score");
const coolPositionElement = document.querySelector("#cool-position");
const hotProgramNameElement = document.querySelector("#hot-program-name");
const hotItemsElement = document.querySelector("#hot-items");
const hotScoreElement = document.querySelector("#hot-score");
const hotPositionElement = document.querySelector("#hot-position");
const logOutputElement = document.querySelector("#log-output");
const runButton = document.querySelector("#run-button");
const pauseButton = document.querySelector("#pause-button");
const resumeButton = document.querySelector("#resume-button");
const stopButton = document.querySelector("#stop-button");
const stepButton = document.querySelector("#step-button");
const pythonFileInput = document.querySelector("#python-file");
const coolPythonFileInput = document.querySelector("#cool-python-file");
const hotPythonFileInput = document.querySelector("#hot-python-file");
const editorMapFileInput = document.querySelector("#editor-map-file");
const logTabs = document.querySelectorAll(".log-tab");
const viewTabs = document.querySelectorAll(".tab[data-view]");
const testerView = document.querySelector("#tester-view");
const editorView = document.querySelector("#editor-view");
const paletteButtons = document.querySelectorAll(".palette-button");
const mapAppliedMessage = document.querySelector("#map-applied-message");
const newMapButton = document.querySelector("#new-map-button");
const downloadMapButton = document.querySelector("#download-map-button");
const applyMapButton = document.querySelector("#apply-map-button");
const downloadLogButton = document.querySelector("#download-log-button");
const randomMapForm = document.querySelector("#random-map-form");
const randomMapItems = document.querySelector("#random-map-items");
const randomMapBlocks = document.querySelector("#random-map-blocks");
const generateMapButton = document.querySelector("#generate-map-button");

let currentState = null;
let currentMode = "development";
let currentSocket = null;
let renderedBoardKey = null;
let renderedSummary = null;
let socketGeneration = 0;
let activeLog = "history";
let selectedCellValue = 0;
let editorGrid = null;
const mapWidth = 15;
const mapHeight = 17;
const defaultCoolPosition = { x: 2, y: 2 };

function clearElement(element) {
  while (element.firstChild) {
    element.removeChild(element.firstChild);
  }
}

function valueOrFallback(value, fallback) {
  return value === null || value === undefined ? fallback : value;
}

function reportFrontendError(message) {
  if (window.chaserFrontendDiagnostics) {
    window.chaserFrontendDiagnostics.show(message);
  }
}

function clearFrontendError() {
  if (window.chaserFrontendDiagnostics) {
    window.chaserFrontendDiagnostics.clear();
  }
}

function cellClass(value) {
  if (value === 1) return "player";
  if (value === 2) return "block";
  if (value === 3) return "item";
  return "floor";
}

function cellLabel(value) {
  if (value === 1) return "P";
  if (value === 2) return "";
  if (value === 3) return "★";
  return "";
}

function renderBoard(board, highlight = null, players = null) {
  clearElement(boardElement);
  const highlightCells = new Set(
    ((highlight && highlight.cells) || []).map((cell) => `${cell.x},${cell.y}`),
  );
  const coolPosition = players && players.COOL ? players.COOL.position : null;
  const hotPosition = players && players.HOT ? players.HOT.position : null;
  for (let y = 0; y < board.length; y += 1) {
    for (let x = 0; x < board[y].length; x += 1) {
      const value = board[y][x];
      const cell = document.createElement("div");
      const isCool = coolPosition && coolPosition.x === x && coolPosition.y === y;
      const isHot = hotPosition && hotPosition.x === x && hotPosition.y === y;
      if (isCool && isHot) {
        cell.className = "cell player-overlap";
        cell.textContent = "C/H";
        cell.title = "COOL / HOT";
      } else if (isCool) {
        cell.className = "cell player-cool";
        cell.textContent = "C";
        cell.title = "COOL";
      } else if (isHot) {
        cell.className = "cell player-hot";
        cell.textContent = "H";
        cell.title = "HOT";
      } else {
        cell.className = `cell ${cellClass(value)}`;
        cell.textContent = cellLabel(value);
      }
      if (highlightCells.has(`${x},${y}`)) {
        cell.classList.add("is-highlight", `is-highlight-${highlight.command}`);
      }
      boardElement.append(cell);
    }
  }
}

function boardRenderKey(board, highlight, players) {
  const playerPositions = players
    ? {
        COOL: players.COOL ? players.COOL.position : null,
        HOT: players.HOT ? players.HOT.position : null,
      }
    : null;
  return JSON.stringify([board, highlight || null, playerPositions]);
}

function renderBoardIfChanged(board, highlight = null, players = null) {
  const nextKey = boardRenderKey(board, highlight, players);
  if (nextKey === renderedBoardKey) return;
  renderBoard(board, highlight, players);
  renderedBoardKey = nextKey;
}

function cloneGrid(grid) {
  return grid.map((row) => row.slice());
}

function createBlankMap() {
  const grid = [];
  for (let y = 0; y < mapHeight; y += 1) {
    const row = [];
    for (let x = 0; x < mapWidth; x += 1) {
      row.push(0);
    }
    grid.push(row);
  }
  grid[defaultCoolPosition.y][defaultCoolPosition.x] = 1;
  return grid;
}

function setEditorGrid(grid) {
  editorGrid = cloneGrid(grid);
  renderEditorBoard();
  mapAppliedMessage.textContent = "";
}

function renderEditorBoard() {
  clearElement(editorBoardElement);
  const coolPosition = findCellPosition(editorGrid, 1);
  const hotPosition = coolPosition ? pointSymmetricPosition(coolPosition) : null;
  for (let y = 0; y < editorGrid.length; y += 1) {
    for (let x = 0; x < editorGrid[y].length; x += 1) {
      const value = editorGrid[y][x];
      const cell = document.createElement("button");
      cell.type = "button";
      const isCool = coolPosition && coolPosition.x === x && coolPosition.y === y;
      const isHot = hotPosition && hotPosition.x === x && hotPosition.y === y;
      if (isCool && isHot) {
        cell.className = "cell player-overlap";
        cell.textContent = "C/H";
        cell.title = "Coolを中央には配置できません";
      } else if (isHot) {
        cell.className = "cell player-hot";
        cell.textContent = "H";
        cell.title = "Hot開始位置（Coolから点対称に自動配置）";
      } else {
        cell.className = `cell ${cellClass(value)}`;
        cell.textContent = cellLabel(value);
      }
      cell.addEventListener("click", () => editCell(x, y));
      editorBoardElement.append(cell);
    }
  }
}

function editCell(x, y) {
  const coolPosition = findCellPosition(editorGrid, 1);
  const hotPosition = coolPosition ? pointSymmetricPosition(coolPosition) : null;
  if (
    selectedCellValue !== 1 &&
    hotPosition &&
    hotPosition.x === x &&
    hotPosition.y === y &&
    !(coolPosition && coolPosition.x === x && coolPosition.y === y)
  ) {
    return;
  }
  if (selectedCellValue === 1) {
    const nextHotPosition = pointSymmetricPosition({ x, y });
    if (nextHotPosition.x === x && nextHotPosition.y === y) {
      return;
    }
  }
  if (editorGrid[y][x] === selectedCellValue) return;
  if (selectedCellValue === 1) {
    for (let row = 0; row < mapHeight; row += 1) {
      for (let column = 0; column < mapWidth; column += 1) {
        if (editorGrid[row][column] === 1) {
          editorGrid[row][column] = 0;
        }
      }
    }
    const nextHotPosition = pointSymmetricPosition({ x, y });
    editorGrid[nextHotPosition.y][nextHotPosition.x] = 0;
  }
  editorGrid[y][x] = selectedCellValue;
  renderEditorBoard();
  mapAppliedMessage.textContent = "";
}

function renderHistory(history) {
  return history
    .map((record) => {
      const direction = record.direction ? `_${record.direction}` : "";
      const position = `(${record.position.x}, ${record.position.y})`;
      const result = record.result ? ` result=[${record.result.join(",")}]` : "";
      const message = record.message ? ` ${record.message}` : "";
      const turn = valueOrFallback(record.turn, valueOrFallback(record.completed_turns, 0));
      const side = record.side ? ` | ${record.side}` : "";
      return `Turn ${String(turn).padStart(3, "0")}${side} | ${record.command}${direction} | ${position}${result}${message}`;
    })
    .join("\n");
}

function renderLog() {
  if (!currentState) return;
  logOutputElement.textContent = currentLogText();
  logOutputElement.scrollTop = logOutputElement.scrollHeight;
}

function currentLogText() {
  if (!currentState) return "";
  if (activeLog === "stderr") return currentState.stderr || "";
  if (activeLog === "history") return renderHistory(currentState.history || []);
  return currentState.stdout || "";
}

function renderState(state) {
  currentState = state;
  const battlePlayers = currentMode === "battle" ? state.players : null;
  renderBoardIfChanged(state.board, state.highlight, battlePlayers);
  if (editorGrid === null) {
    setEditorGrid(parseMapJsonText(state.map_json));
  }
  renderExecutionSummary(state);
  messageElement.textContent = state.message || "";
  const programReady = currentMode === "battle" ? state.battle_ready : state.program_ready;
  runButton.disabled = state.status !== "READY" || !programReady;
  pauseButton.disabled = state.status !== "RUNNING";
  resumeButton.disabled = state.status !== "PAUSED";
  stopButton.disabled = false;
  stepButton.disabled = !["READY", "PAUSED"].includes(state.status) || !programReady;
  renderLog();
  clearFrontendError();
}

function renderExecutionSummary(state) {
  const isBattle = currentMode === "battle";
  const actions = (state.history || []).filter((record) =>
    ["walk", "look", "search", "put"].includes(record.command) ||
    record.command === "invalid_command",
  );
  const reset =
    renderedSummary === null ||
    renderedSummary.mode !== currentMode ||
    state.status === "READY" ||
    actions.length < renderedSummary.actionCount;
  if (reset) {
    renderedSummary = { mode: currentMode, actionCount: 0, COOL: null, HOT: null };
  }
  const players = isBattle
    ? state.players
    : {
        COOL: {
          program_name: state.program_name,
          items: state.items,
          score: state.score,
          position: state.position || findCellPosition(state.board, 1),
        },
      };
  const updated = {};
  for (const side of isBattle ? ["COOL", "HOT"] : ["COOL"]) {
    const completed = actions.filter((record) => !isBattle || record.side === side).length;
    updated[side] = renderedSummary[side] !== completed;
    renderPlayerSummary(side, players[side], updated[side]);
    renderedSummary[side] = completed;
  }
  // Only a completed action changes the counters; get_ready and log updates do not.
  if (reset || (isBattle ? updated.HOT : updated.COOL)) {
    const lastAction = actions.length > 0 ? actions[actions.length - 1] : null;
    const completedTurns = state.status === "READY"
      ? 0
      : isBattle
        ? state.completed_turns
        : lastAction ? lastAction.turn : 0;
    const remainingTurns = isBattle
      ? state.remaining_turns
      : Math.max(valueOrFallback(state.turn_limit, 100) - completedTurns, 0);
    completedTurnsElement.textContent = completedTurns;
    remainingTurnsElement.textContent = remainingTurns;
  }
  renderedSummary.actionCount = actions.length;
  battleResultElement.textContent = isBattle ? battleResultText(state.winner) : "";
}

function renderPlayerSummary(side, player, updateAction) {
  const elements =
    side === "COOL"
      ? {
          program: coolProgramNameElement,
          items: coolItemsElement,
          score: coolScoreElement,
          position: coolPositionElement,
        }
      : {
          program: hotProgramNameElement,
          items: hotItemsElement,
          score: hotScoreElement,
          position: hotPositionElement,
        };
  elements.program.textContent = player.program_name;
  if (!updateAction) return;
  elements.items.textContent = player.items;
  elements.score.textContent = player.score;
  elements.position.textContent = formatPosition(player.position);
}

function battleResultText(winner) {
  if (winner === "COOL") return "COOL 勝利";
  if (winner === "HOT") return "HOT 勝利";
  if (winner === "DRAW") return "引き分け";
  return "";
}

function formatPosition(position) {
  if (!position) return "-";
  return `${position.x}, ${position.y}`;
}

function gridToMapJson(grid, filename = "editor") {
  const cool = findCellPosition(grid, 1) || defaultCoolPosition;
  const hot = pointSymmetricPosition(cool);
  return `${JSON.stringify(
    {
      name: filename,
      room_id: filename,
      map_size_x: mapWidth,
      map_size_y: mapHeight,
      map_data: internalGridToProductionGrid(grid, cool),
      cool: { status: false, turn: false, x: cool.x, y: cool.y },
      hot: { status: false, turn: false, x: hot.x, y: hot.y },
      turn: 100,
      cpu: {
        level: "2?hotoke=0&item=1&naname=1",
        turn: "cool",
        advanced_option: {},
      },
    },
    null,
    2,
  )}\n`;
}

function parseMapJsonText(text) {
  const map = JSON.parse(text);
  return productionGridToInternalGrid(map.map_data);
}

function internalGridToProductionGrid(grid, cool) {
  const rows = grid.map((row) =>
    row.map((value) => {
      if (value === 1) return 3;
      if (value === 2) return 1;
      if (value === 3) return 2;
      return 0;
    }),
  );
  const hot = pointSymmetricPosition(cool);
  if (hot.x !== cool.x || hot.y !== cool.y) rows[hot.y][hot.x] = 4;
  return rows;
}

function productionGridToInternalGrid(grid) {
  return grid.map((row) =>
    row.map((value) => {
      if (value === 1) return 2;
      if (value === 2) return 3;
      if (value === 3) return 1;
      return 0;
    }),
  );
}

function pointSymmetricPosition(position) {
  return { x: mapWidth - 1 - position.x, y: mapHeight - 1 - position.y };
}

function findCellPosition(grid, value) {
  for (let y = 0; y < grid.length; y += 1) {
    for (let x = 0; x < grid[y].length; x += 1) {
      if (grid[y][x] === value) return { x, y };
    }
  }
  return null;
}

async function validateEditorGrid(content) {
  const payload = { filename: "editor.json", content };
  const [developmentResponse, battleResponse] = await Promise.all([
    postJson("/api/map/validate", payload),
    postJson("/api/battle/map/validate", payload),
  ]);
  const developmentResult = await developmentResponse.json();
  const battleResult = await battleResponse.json();
  const result = developmentResult.ok ? battleResult : developmentResult;
  return result.ok;
}

async function refreshState() {
  const requestedMode = currentMode;
  try {
    const response = await fetch(statePath(requestedMode));
    if (!response.ok) {
      throw new Error(await errorMessageFromResponse(response));
    }
    if (requestedMode !== currentMode) return;
    renderState(await response.json());
  } catch (error) {
    reportFrontendError(`状態取得に失敗しました: ${error.message}`);
  }
}

async function runProgram() {
  await postControl("run");
}

async function postControl(action) {
  const requestedMode = currentMode;
  try {
    const response = await fetch(controlPath(action, requestedMode), { method: "POST" });
    if (!response.ok) {
      messageElement.textContent = await errorMessageFromResponse(response);
      return;
    }
    if (requestedMode !== currentMode) return;
    renderState(await response.json());
  } catch (error) {
    messageElement.textContent = `通信に失敗しました: ${error.message}`;
  }
}

async function loadPythonFile(file, side = null) {
  const content = await file.text();
  const path =
    side === null ? "/api/program" : `/api/battle/program/${side.toLowerCase()}`;
  try {
    const response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ filename: file.name, content }),
    });
    if (!response.ok) {
      messageElement.textContent = await errorMessageFromResponse(response);
      return;
    }
    renderState(await response.json());
  } catch (error) {
    messageElement.textContent = `Python ファイルの読み込みに失敗しました: ${error.message}`;
  }
}

async function importEditorMap(file) {
  mapAppliedMessage.textContent = "";
  try {
    const content = await file.text();
    const response = await fetch("/api/map/validate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ filename: file.name, content }),
    });
    const result = await response.json();
    if (!result.ok) return;
    setEditorGrid(parseMapJsonText(content));
  } catch {
    return;
  }
}

async function applyEditorMap() {
  if (applyMapButton.disabled) return;
  mapAppliedMessage.textContent = "";
  applyMapButton.disabled = true;
  try {
    const content = gridToMapJson(editorGrid);
    if (!(await validateEditorGrid(content))) return;
    const [developmentResponse, battleResponse] = await Promise.all([
      postJson("/api/default-map", { filename: "default.json", content }),
      postJson("/api/battle/map", { filename: "default.json", content }),
    ]);
    const failedResponse = !developmentResponse.ok
      ? developmentResponse
      : !battleResponse.ok
        ? battleResponse
        : null;
    if (failedResponse) return;
    const [developmentState, battleState] = await Promise.all([
      developmentResponse.json(), battleResponse.json(),
    ]);
    const failedState = [developmentState, battleState].find(
      (state) => state.runner_status === "MAP_ERROR",
    );
    if (failedState) return;
    renderState(currentMode === "battle" ? battleState : developmentState);
    if (gridToMapJson(editorGrid) === content) {
      mapAppliedMessage.textContent = "マップを反映しました";
    }
  } catch {
    return;
  } finally {
    applyMapButton.disabled = false;
  }
}

function downloadEditorMap() {
  downloadTextFile("chaser-map.json", gridToMapJson(editorGrid, "chaser-map"), "application/json");
}

function downloadCurrentLog() {
  downloadTextFile(`chaser-${activeLog}.log`, currentLogText());
}

function downloadTextFile(filename, content, type = "text/plain;charset=utf-8") {
  const blob = new Blob([content], { type });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = filename;
  link.click();
  URL.revokeObjectURL(link.href);
}

async function errorMessageFromResponse(response) {
  const contentType = response.headers.get("Content-Type") || "";
  if (contentType.includes("application/json")) {
    const data = await response.json();
    if (data.detail) return data.detail;
  }
  return await response.text();
}

function statePath(mode = currentMode) {
  return mode === "battle" ? "/api/battle/state" : "/api/state";
}

function controlPath(action, mode = currentMode) {
  return mode === "battle" ? `/api/battle/${action}` : `/api/${action}`;
}

async function postJson(path, payload) {
  return await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

async function switchMode(nextMode) {
  if (nextMode === currentMode) return;
  if (
    currentState &&
    ["RUNNING", "PAUSED"].includes(currentState.status) &&
    !window.confirm("実行中のゲームを終了してモードを切り替えますか？")
  ) {
    return;
  }

  if (currentState && ["RUNNING", "PAUSED"].includes(currentState.status)) {
    const response = await fetch(controlPath("stop"), { method: "POST" });
    if (!response.ok) {
      messageElement.textContent = await errorMessageFromResponse(response);
      return;
    }
  }

  socketGeneration += 1;
  if (currentSocket !== null) {
    currentSocket.close();
    currentSocket = null;
  }
  currentMode = nextMode;
  testerView.dataset.mode = currentMode;
  developmentModeButton.classList.toggle("is-active", currentMode === "development");
  battleModeButton.classList.toggle("is-active", currentMode === "battle");
  developmentModeButton.setAttribute("aria-pressed", String(currentMode === "development"));
  battleModeButton.setAttribute("aria-pressed", String(currentMode === "battle"));

  await postControl("reset");
  connectWebSocket();
}

function connectWebSocket() {
  socketGeneration += 1;
  const generation = socketGeneration;
  if (currentSocket !== null) {
    currentSocket.close();
  }
  const protocol = window.location.protocol === "https:" ? "wss" : "ws";
  const path = currentMode === "battle" ? "/ws/battle" : "/ws";
  const socket = new WebSocket(`${protocol}://${window.location.host}${path}`);
  currentSocket = socket;
  socket.addEventListener("message", (event) => {
    if (generation === socketGeneration) {
      renderState(JSON.parse(event.data));
    }
  });
  socket.addEventListener("error", () => {
    if (generation === socketGeneration) {
      reportFrontendError("リアルタイム接続に失敗しました。");
    }
  });
  socket.addEventListener("close", () => {
    if (generation === socketGeneration) {
      window.setTimeout(connectWebSocket, 1000);
    }
  });
}

runButton.addEventListener("click", runProgram);
pauseButton.addEventListener("click", () => postControl("pause"));
resumeButton.addEventListener("click", () => postControl("resume"));
stopButton.addEventListener("click", () => postControl("stop"));
stepButton.addEventListener("click", () => postControl("step"));
developmentModeButton.addEventListener("click", () => switchMode("development"));
battleModeButton.addEventListener("click", () => switchMode("battle"));

pythonFileInput.addEventListener("change", (event) => {
  const [file] = event.target.files;
  if (file) {
    loadPythonFile(file).finally(() => {
      event.target.value = "";
    });
  } else {
    event.target.value = "";
  }
});

coolPythonFileInput.addEventListener("change", (event) => {
  const [file] = event.target.files;
  if (file) {
    loadPythonFile(file, "COOL").finally(() => {
      event.target.value = "";
    });
  } else {
    event.target.value = "";
  }
});

hotPythonFileInput.addEventListener("change", (event) => {
  const [file] = event.target.files;
  if (file) {
    loadPythonFile(file, "HOT").finally(() => {
      event.target.value = "";
    });
  } else {
    event.target.value = "";
  }
});

for (const tab of logTabs) {
  tab.addEventListener("click", () => {
    activeLog = tab.dataset.log;
    for (const otherTab of logTabs) {
      otherTab.classList.toggle("is-active", otherTab === tab);
    }
    renderLog();
  });
}

for (const tab of viewTabs) {
  tab.addEventListener("click", () => {
    const isEditor = tab.dataset.view === "editor";
    testerView.classList.toggle("is-hidden", isEditor);
    editorView.classList.toggle("is-hidden", !isEditor);
    for (const otherTab of viewTabs) {
      otherTab.classList.toggle("is-active", otherTab === tab);
    }
  });
}

for (const button of paletteButtons) {
  button.addEventListener("click", () => {
    selectedCellValue = Number(button.dataset.value);
    for (const otherButton of paletteButtons) {
      otherButton.classList.toggle("is-active", otherButton === button);
    }
  });
}

newMapButton.addEventListener("click", () => {
  setEditorGrid(createBlankMap());
});

editorMapFileInput.addEventListener("change", (event) => {
  const [file] = event.target.files;
  if (file) {
    importEditorMap(file).finally(() => {
      event.target.value = "";
    });
  } else {
    event.target.value = "";
  }
});

downloadMapButton.addEventListener("click", downloadEditorMap);
applyMapButton.addEventListener("click", applyEditorMap);
downloadLogButton.addEventListener("click", downloadCurrentLog);

randomMapForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (generateMapButton.disabled) return;
  mapAppliedMessage.textContent = "";
  generateMapButton.disabled = true;
  try {
    const itemCount = Number(randomMapItems.value);
    const blockCount = Number(randomMapBlocks.value);
    if (!Number.isInteger(itemCount) || itemCount < 7 || itemCount > 251 || itemCount % 2 === 0) {
      return;
    }
    if (!Number.isInteger(blockCount) || blockCount < 2 || blockCount > 246 || blockCount % 2) {
      return;
    }
    if (itemCount + blockCount > 253) {
      return;
    }
    const cool = editorGrid && findCellPosition(editorGrid, 1);
    if (!cool) return;
    const previousGrid = JSON.stringify(editorGrid);
    const response = await postJson("/api/map/generate", {
      item_count: itemCount,
      block_count: blockCount,
      cool,
    });
    if (!response.ok) return;
    const result = await response.json();
    if (JSON.stringify(editorGrid) !== previousGrid) {
      return;
    }
    const nextGrid = parseMapJsonText(result.map_json);
    setEditorGrid(nextGrid);
  } catch {
    return;
  } finally {
    generateMapButton.disabled = false;
  }
});

document.documentElement.setAttribute("data-app-ready", "true");
refreshState();
connectWebSocket();
window.setInterval(() => {
  if (currentState && ["RUNNING", "PAUSED"].includes(currentState.status)) {
    refreshState();
  }
}, 500);
