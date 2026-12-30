// Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

// This preload is only installed on the static, sandboxed studio window.
const { contextBridge, ipcRenderer, webUtils } = require('electron');

if (process.isMainFrame && location.protocol === 'file:') {
  const invoke = (method, args = {}) => ipcRenderer.invoke('jiuwendive:files', method, args).then(reply => {
    if (!reply || reply.error) throw new Error(reply?.error || '工作台连接已断开');
    return reply.result;
  });
  const subscribe = (channel, callback) => {
    if (typeof callback !== 'function') throw new TypeError('Expected a callback');
    const listener = (_event, data) => callback(data);
    ipcRenderer.on(channel, listener);
    return () => ipcRenderer.removeListener(channel, listener);
  };
  contextBridge.exposeInMainWorld('jiuwendiveStudio', Object.freeze({
    state: () => invoke('state'),
    create: wish => invoke('create', { wish }),
    select: agentId => invoke('select', { agentId }),
    importFiles: (folder, ocr) => invoke('pick', { folder: folder === true, ocr: ocr === true }),
    drop: (files, ocr) => {
      if (!Array.isArray(files) || files.length > 4000) return Promise.reject(new Error('请分批选择文件'));
      // Synthetic File objects have no filesystem path. Never accept renderer strings for local reads.
      const paths = files.map(file => webUtils.getPathForFile(file)).filter(Boolean);
      if (!paths.length) return Promise.reject(new Error('请从文件管理器拖入本机资料'));
      return invoke('drop', { paths, ocr: ocr === true });
    },
    refresh: ocr => invoke('refresh', { ocr: ocr === true }),
    example: () => invoke('example'),
    remove: fileId => invoke('remove', { fileId }),
    indexArchive: fileId => invoke('indexArchive', { fileId }),
    indexRecording: (fileId, version) => invoke('indexRecording', { fileId, version }),
    rename: name => invoke('rename', { name }),
    reindex: () => invoke('reindex'),
    downloadModel: () => invoke('downloadModel'),
    preview: (fileId, segmentId) => invoke('preview', { fileId, segmentId }),
    ask: query => invoke('ask', { query }),
    analyze: (operation, ids) => invoke('analyze', { operation, ids }),
    exportResult: (resultId, format) => invoke('exportResult', { resultId, format }),
    exportTemplate: () => invoke('exportTemplate'),
    exportBundle: (ids, originals = false) => invoke('exportBundle', { ids, originals: originals === true }),
    importTemplate: () => invoke('importTemplate'),
    reveal: fileId => invoke('reveal', { fileId }),
    revealAgent: () => invoke('revealAgent'),
    cancel: () => invoke('cancel'),
    onProgress: callback => subscribe('jiuwendive:files-progress', callback),
    onState: callback => subscribe('jiuwendive:files-state', callback),
  }));
}
