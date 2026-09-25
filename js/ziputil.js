/* ziputil.js — 站点公共 ZIP 构装（STORE 不压缩，纯 ES6 + TypedArray）
   提取自 batchdl.js 同款已验证实现：CRC32 查表 + UTF-8 文件名（flag 0x0800）。
   供需要前端打包的场景复用（播出串联单批量导出等）；batchdl.js 保留独立副本。
   用法：OaZip.buildZip([{name, data:Uint8Array}, ...]) → Blob */
(() => {
  'use strict';

  const crcTable = (() => {
    const t = new Uint32Array(256);
    for (let n = 0; n < 256; n++) {
      let c = n;
      for (let k = 0; k < 8; k++) { c = (c & 1) ? (0xEDB88320 ^ (c >>> 1)) : (c >>> 1); }
      t[n] = c >>> 0;
    }
    return t;
  })();

  const crc32 = (u8) => {
    let c = 0xFFFFFFFF;
    for (let i = 0; i < u8.length; i++) { c = crcTable[(c ^ u8[i]) & 0xFF] ^ (c >>> 8); }
    return (c ^ 0xFFFFFFFF) >>> 0;
  };

  const buildZip = (files) => {
    const enc = new TextEncoder();
    const now = new Date();
    const dosTime = ((now.getHours() << 11) | (now.getMinutes() << 5) | (now.getSeconds() >> 1)) & 0xFFFF;
    const dosDate = (((now.getFullYear() - 1980) << 9) | ((now.getMonth() + 1) << 5) | now.getDate()) & 0xFFFF;
    const local = [];
    const central = [];
    let offset = 0;
    for (const f of files) {
      const name = enc.encode(f.name);
      const sum = crc32(f.data);
      const size = f.data.length;
      const lfh = new DataView(new ArrayBuffer(30));
      lfh.setUint32(0, 0x04034b50, true);
      lfh.setUint16(4, 20, true);
      lfh.setUint16(6, 0x0800, true);
      lfh.setUint16(8, 0, true);
      lfh.setUint16(10, dosTime, true);
      lfh.setUint16(12, dosDate, true);
      lfh.setUint32(14, sum, true);
      lfh.setUint32(18, size, true);
      lfh.setUint32(22, size, true);
      lfh.setUint16(26, name.length, true);
      lfh.setUint16(28, 0, true);
      local.push(new Uint8Array(lfh.buffer), name, f.data);
      const cdh = new DataView(new ArrayBuffer(46));
      cdh.setUint32(0, 0x02014b50, true);
      cdh.setUint16(4, 20, true);
      cdh.setUint16(6, 20, true);
      cdh.setUint16(8, 0x0800, true);
      cdh.setUint16(10, 0, true);
      cdh.setUint16(12, dosTime, true);
      cdh.setUint16(14, dosDate, true);
      cdh.setUint32(16, sum, true);
      cdh.setUint32(20, size, true);
      cdh.setUint32(24, size, true);
      cdh.setUint16(28, name.length, true);
      cdh.setUint16(30, 0, true);
      cdh.setUint16(32, 0, true);
      cdh.setUint16(34, 0, true);
      cdh.setUint16(36, 0, true);
      cdh.setUint32(38, 0, true);
      cdh.setUint32(42, offset, true);
      central.push(new Uint8Array(cdh.buffer), name);
      offset += 30 + name.length + size;
    }
    let cdSize = 0;
    central.forEach((c) => { cdSize += c.length; });
    const eocd = new DataView(new ArrayBuffer(22));
    eocd.setUint32(0, 0x06054b50, true);
    eocd.setUint16(4, 0, true);
    eocd.setUint16(6, 0, true);
    eocd.setUint16(8, files.length, true);
    eocd.setUint16(10, files.length, true);
    eocd.setUint32(12, cdSize, true);
    eocd.setUint32(16, offset, true);
    eocd.setUint16(20, 0, true);
    return new Blob([...local, ...central, new Uint8Array(eocd.buffer)], { type: 'application/zip' });
  };

  const saveBlob = (blob, name) => {
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
  };

  const safeName = (s) => (String(s || '')
    .replace(/[\\/:*?"<>|\r\n\t]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 80)) || '未命名';

  const pad2 = (n) => String(n).padStart(2, '0');

  window.OaZip = { buildZip, saveBlob, safeName, pad2 };
})();
