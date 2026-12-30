// Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

// Standalone desktop entry. File tools work without enabling the microphone or the desktop controller.
const { app, BrowserWindow, dialog, powerMonitor, shell } = require('electron');
const { createStudio } = require('./jiuwendive_studio.cjs');

const idx = process.argv.indexOf('--agent');
const selected = idx < 0 ? '' : process.argv[idx + 1];
const activate = process.argv.includes('--activate-existing');
const focusMain = process.argv.includes('--focus-main');
const valid = id => typeof id === 'string' && /^(?:[a-f0-9]{32})?$/.test(id);
app.setName('jiuwendive');

// The shortcut protocol carries only an existing local id, never a path or a command.
function launch() {
  if (!valid(selected) || (idx >= 0 && !selected)) return app.exit(64);
  if (activate) app.dock?.hide();
  const data = { kind: focusMain ? 'jiuwendive-main' : 'jiuwendive-studio', agentId: selected };
  if (!app.requestSingleInstanceLock(data)) return app.quit();
  // An activation request may race the first launch or a clean shutdown.
  // Never initialize the file engine with the secondary process's environment.
  if (activate) return app.exit(75);
  const studio = createStudio({ BrowserWindow, dialog, powerMonitor, shell, selected });
  let closing = false;
  app.on('second-instance', (_event, _argv, _cwd, incoming) => {
    if (closing || !valid(incoming?.agentId) ||
        !['jiuwendive-studio', 'jiuwendive-main'].includes(incoming.kind)) return;
    void studio.open('', '', undefined, incoming.agentId).catch(() => {
      if (!closing) dialog.showErrorBox('jiuwendive', '无法切换助手，请等待当前任务完成后再试。');
    });
  });
  app.whenReady().then(() => studio.open()).then(() => {
    console.log('[jiuwendive] file studio loaded');
  }).catch(() => {
    if (!closing) dialog.showErrorBox('jiuwendive', '无法启动文件工作台。请检查本地运行包和工具目录。');
    app.quit();
  });
  app.on('window-all-closed', () => app.quit());
  app.once('before-quit', () => {
    closing = true;
    void studio.stop();
  });
}

launch();
