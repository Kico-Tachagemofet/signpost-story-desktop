'use strict';

// Zero-dependency offline ISO/IEC 18004 QR Code generator (Byte mode, Versions 1-10).
// Outputs deterministic matrix and compact inline SVG path with quiet-zone margin.

const MODE_BYTE = 0b0100;

const ECL_CONFIG = Object.freeze({
  L: Object.freeze({
    formatBits: 0b01,
    // Each version entry is an array of [dataCodewords, ecCodewords] per block (Group 1 then Group 2).
    // Total codewords V1..V10: [26, 44, 70, 100, 134, 172, 196, 242, 292, 346]
    blocks: Object.freeze([
      null,
      Object.freeze([[19, 7]]),
      Object.freeze([[34, 10]]),
      Object.freeze([[55, 15]]),
      Object.freeze([[80, 20]]),
      Object.freeze([[108, 26]]),
      Object.freeze([[68, 18], [68, 18]]),
      Object.freeze([[78, 20], [78, 20]]),
      Object.freeze([[97, 24], [97, 24]]),
      Object.freeze([[116, 30], [116, 30]]),
      Object.freeze([[68, 18], [68, 18], [69, 18], [69, 18]]),
    ]),
  }),
  M: Object.freeze({
    formatBits: 0b00,
    blocks: Object.freeze([
      null,
      Object.freeze([[16, 10]]),
      Object.freeze([[28, 16]]),
      Object.freeze([[44, 26]]),
      Object.freeze([[32, 18], [32, 18]]),
      Object.freeze([[43, 24], [43, 24]]),
      Object.freeze([[27, 16], [27, 16], [27, 16], [27, 16]]),
      Object.freeze([[31, 18], [31, 18], [31, 18], [31, 18]]),
      Object.freeze([[38, 22], [38, 22], [39, 22], [39, 22]]),
      Object.freeze([[36, 22], [36, 22], [36, 22], [37, 22], [37, 22]]),
      Object.freeze([[43, 26], [43, 26], [43, 26], [43, 26], [44, 26]]),
    ]),
  }),
});

const ALIGNMENT_COORDS = Object.freeze([
  null,
  Object.freeze([]),
  Object.freeze([6, 18]),
  Object.freeze([6, 22]),
  Object.freeze([6, 26]),
  Object.freeze([6, 30]),
  Object.freeze([6, 34]),
  Object.freeze([6, 22, 38]),
  Object.freeze([6, 24, 42]),
  Object.freeze([6, 26, 46]),
  Object.freeze([6, 28, 50]),
]);

// GF(256) log/antilog tables with primitive polynomial x^8 + x^4 + x^3 + x^2 + 1 (0x11d)
const GF_EXP = new Uint8Array(512);
const GF_LOG = new Uint8Array(256);
(() => {
  let x = 1;
  for (let i = 0; i < 255; i += 1) {
    GF_EXP[i] = x;
    GF_LOG[x] = i;
    x <<= 1;
    if (x & 0x100) x ^= 0x11d;
  }
  for (let i = 255; i < 512; i += 1) {
    GF_EXP[i] = GF_EXP[i - 255];
  }
})();

const RS_POLY_CACHE = new Map();

function gfMul(a, b) {
  if (a === 0 || b === 0) return 0;
  return GF_EXP[GF_LOG[a] + GF_LOG[b]];
}

function getRsGeneratorPoly(degree) {
  const cached = RS_POLY_CACHE.get(degree);
  if (cached) return cached;
  let poly = new Uint8Array([1]);
  for (let i = 0; i < degree; i += 1) {
    const next = new Uint8Array(poly.length + 1);
    const root = GF_EXP[i];
    for (let j = 0; j < poly.length; j += 1) {
      next[j] ^= poly[j];
      next[j + 1] ^= gfMul(poly[j], root);
    }
    poly = next;
  }
  RS_POLY_CACHE.set(degree, poly);
  return poly;
}

function computeRsRemainder(dataBytes, ecCount) {
  const poly = getRsGeneratorPoly(ecCount);
  const rem = new Uint8Array(ecCount);
  for (let i = 0; i < dataBytes.length; i += 1) {
    const factor = dataBytes[i] ^ rem[0];
    rem.copyWithin(0, 1);
    rem[ecCount - 1] = 0;
    if (factor !== 0) {
      for (let j = 0; j < ecCount; j += 1) {
        rem[j] ^= gfMul(poly[j + 1], factor);
      }
    }
  }
  return rem;
}

function charCountBits(version) {
  return version <= 9 ? 8 : 16;
}

function appendBits(bits, value, length) {
  for (let i = length - 1; i >= 0; i -= 1) {
    bits.push((value >>> i) & 1);
  }
}

function selectVersion(byteLength, eclEntry) {
  for (let version = 1; version <= 10; version += 1) {
    const blockSpecs = eclEntry.blocks[version];
    let totalDataCodewords = 0;
    for (const [dataCount] of blockSpecs) totalDataCodewords += dataCount;
    const capacityBits = totalDataCodewords * 8;
    const neededBits = 4 + charCountBits(version) + byteLength * 8;
    if (neededBits <= capacityBits) {
      return { version, totalDataCodewords, blockSpecs };
    }
  }
  return null;
}

function buildDataCodewords(utf8Bytes, version, totalDataCodewords) {
  const capacityBits = totalDataCodewords * 8;
  const bits = [];
  appendBits(bits, MODE_BYTE, 4);
  appendBits(bits, utf8Bytes.length, charCountBits(version));
  for (let i = 0; i < utf8Bytes.length; i += 1) {
    appendBits(bits, utf8Bytes[i], 8);
  }
  const terminatorLen = Math.min(4, capacityBits - bits.length);
  appendBits(bits, 0, terminatorLen);
  while (bits.length % 8 !== 0) bits.push(0);

  const codewords = new Uint8Array(totalDataCodewords);
  const filledBytes = bits.length >>> 3;
  for (let i = 0; i < filledBytes; i += 1) {
    let byte = 0;
    for (let b = 0; b < 8; b += 1) {
      byte = (byte << 1) | bits[i * 8 + b];
    }
    codewords[i] = byte;
  }
  for (let i = filledBytes, padIdx = 0; i < totalDataCodewords; i += 1, padIdx += 1) {
    codewords[i] = (padIdx & 1) === 0 ? 0xec : 0x11;
  }
  return codewords;
}

function interleaveBlocks(dataCodewords, blockSpecs) {
  const dataBlocks = [];
  const ecBlocks = [];
  let offset = 0;
  let maxDataLen = 0;
  let maxEcLen = 0;

  for (const [dataCount, ecCount] of blockSpecs) {
    const slice = dataCodewords.subarray(offset, offset + dataCount);
    offset += dataCount;
    dataBlocks.push(slice);
    ecBlocks.push(computeRsRemainder(slice, ecCount));
    if (dataCount > maxDataLen) maxDataLen = dataCount;
    if (ecCount > maxEcLen) maxEcLen = ecCount;
  }

  const out = [];
  for (let col = 0; col < maxDataLen; col += 1) {
    for (let b = 0; b < dataBlocks.length; b += 1) {
      if (col < dataBlocks[b].length) out.push(dataBlocks[b][col]);
    }
  }
  for (let col = 0; col < maxEcLen; col += 1) {
    for (let b = 0; b < ecBlocks.length; b += 1) {
      if (col < ecBlocks[b].length) out.push(ecBlocks[b][col]);
    }
  }
  return out;
}

function computeVersionBits(version) {
  let rem = version;
  for (let i = 0; i < 12; i += 1) {
    rem = (rem << 1) ^ ((rem >>> 11) * 0x1f25);
  }
  return (version << 12) | rem;
}

function computeFormatBits(ecFormatBits, mask) {
  const data = (ecFormatBits << 3) | mask;
  let rem = data;
  for (let i = 0; i < 10; i += 1) {
    rem = (rem << 1) ^ ((rem >>> 9) * 0x537);
  }
  return ((data << 10) | rem) ^ 0x5412;
}

function writeFormatBits(modules, isFunction, size, ecFormatBits, mask) {
  const bits = computeFormatBits(ecFormatBits, mask);
  const setFn = (r, c, bit) => {
    const idx = r * size + c;
    modules[idx] = bit ? 1 : 0;
    isFunction[idx] = 1;
  };

  // Copy 1: around top-left finder
  for (let i = 0; i <= 5; i += 1) setFn(i, 8, (bits >>> i) & 1);
  setFn(7, 8, (bits >>> 6) & 1);
  setFn(8, 8, (bits >>> 7) & 1);
  setFn(8, 7, (bits >>> 8) & 1);
  for (let i = 9; i < 15; i += 1) setFn(8, 14 - i, (bits >>> i) & 1);

  // Copy 2: top-right horizontal & bottom-left vertical
  for (let i = 0; i < 8; i += 1) setFn(8, size - 1 - i, (bits >>> i) & 1);
  for (let i = 8; i < 15; i += 1) setFn(size - 15 + i, 8, (bits >>> i) & 1);
}

function drawFunctionPatterns(version, size, ecFormatBits) {
  const modules = new Uint8Array(size * size);
  const isFunction = new Uint8Array(size * size);
  const setFn = (r, c, dark) => {
    const idx = r * size + c;
    modules[idx] = dark ? 1 : 0;
    isFunction[idx] = 1;
  };

  // Three 7x7 finder patterns + 1-module white separators
  const finderCenters = [
    [3, 3],
    [3, size - 4],
    [size - 4, 3],
  ];
  for (const [cy, cx] of finderCenters) {
    for (let dy = -4; dy <= 4; dy += 1) {
      for (let dx = -4; dx <= 4; dx += 1) {
        const r = cy + dy;
        const c = cx + dx;
        if (r >= 0 && r < size && c >= 0 && c < size) {
          const dist = Math.max(Math.abs(dx), Math.abs(dy));
          setFn(r, c, dist !== 2 && dist !== 4);
        }
      }
    }
  }

  // Horizontal & vertical timing patterns (row 6 & col 6)
  for (let i = 8; i <= size - 9; i += 1) {
    const dark = (i & 1) === 0;
    setFn(6, i, dark);
    setFn(i, 6, dark);
  }

  // Alignment patterns (V2-V10), skipping the 3 finder corners
  const coords = ALIGNMENT_COORDS[version];
  for (let i = 0; i < coords.length; i += 1) {
    for (let j = 0; j < coords.length; j += 1) {
      const cy = coords[i];
      const cx = coords[j];
      if ((cy === 6 && cx === 6)
        || (cy === 6 && cx === size - 7)
        || (cy === size - 7 && cx === 6)) {
        continue;
      }
      for (let dy = -2; dy <= 2; dy += 1) {
        for (let dx = -2; dx <= 2; dx += 1) {
          const dist = Math.max(Math.abs(dx), Math.abs(dy));
          setFn(cy + dy, cx + dx, dist !== 1);
        }
      }
    }
  }

  // Always-dark module at (4 * version + 9, 8)
  setFn(4 * version + 9, 8, true);

  // Reserve format info positions
  writeFormatBits(modules, isFunction, size, ecFormatBits, 0);

  // Version information blocks (V7-V10)
  if (version >= 7) {
    const vBits = computeVersionBits(version);
    for (let i = 0; i < 6; i += 1) {
      for (let j = 0; j < 3; j += 1) {
        const bit = (vBits >>> (i * 3 + j)) & 1;
        setFn(size - 11 + j, i, bit === 1);
        setFn(i, size - 11 + j, bit === 1);
      }
    }
  }

  return { modules, isFunction };
}

function placeCodewords(modules, isFunction, size, codewords) {
  const totalBits = codewords.length * 8;
  let bitIdx = 0;
  let upward = true;

  for (let right = size - 1; right >= 1; right -= 2) {
    if (right === 6) right = 5;
    for (let step = 0; step < size; step += 1) {
      const r = upward ? (size - 1 - step) : step;
      for (let dx = 0; dx < 2; dx += 1) {
        const c = right - dx;
        const pos = r * size + c;
        if (!isFunction[pos]) {
          let bit = 0;
          if (bitIdx < totalBits) {
            bit = (codewords[bitIdx >>> 3] >>> (7 - (bitIdx & 7))) & 1;
            bitIdx += 1;
          }
          modules[pos] = bit;
        }
      }
    }
    upward = !upward;
  }
}

function maskBit(mask, r, c) {
  switch (mask) {
    case 0: return ((r + c) & 1) === 0;
    case 1: return (r & 1) === 0;
    case 2: return c % 3 === 0;
    case 3: return (r + c) % 3 === 0;
    case 4: return (((r >>> 1) + Math.floor(c / 3)) & 1) === 0;
    case 5: return ((r * c) % 2) + ((r * c) % 3) === 0;
    case 6: return ((((r * c) % 2) + ((r * c) % 3)) & 1) === 0;
    case 7: return ((((r + c) & 1) + ((r * c) % 3)) & 1) === 0;
    default: return false;
  }
}

function applyMask(baseModules, isFunction, size, ecFormatBits, mask) {
  const out = new Uint8Array(baseModules);
  for (let r = 0; r < size; r += 1) {
    const rowOffset = r * size;
    for (let c = 0; c < size; c += 1) {
      const idx = rowOffset + c;
      if (!isFunction[idx] && maskBit(mask, r, c)) {
        out[idx] ^= 1;
      }
    }
  }
  writeFormatBits(out, isFunction, size, ecFormatBits, mask);
  return out;
}

function computePenalty(modules, size) {
  let penalty = 0;

  // Rule 1: 5+ consecutive modules of same color in rows and columns
  for (let r = 0; r < size; r += 1) {
    let prev = modules[r * size];
    let run = 1;
    for (let c = 1; c < size; c += 1) {
      const cur = modules[r * size + c];
      if (cur === prev) {
        run += 1;
      } else {
        if (run >= 5) penalty += run - 2;
        prev = cur;
        run = 1;
      }
    }
    if (run >= 5) penalty += run - 2;
  }
  for (let c = 0; c < size; c += 1) {
    let prev = modules[c];
    let run = 1;
    for (let r = 1; r < size; r += 1) {
      const cur = modules[r * size + c];
      if (cur === prev) {
        run += 1;
      } else {
        if (run >= 5) penalty += run - 2;
        prev = cur;
        run = 1;
      }
    }
    if (run >= 5) penalty += run - 2;
  }

  // Rule 2: 2x2 same-color blocks
  for (let r = 0; r < size - 1; r += 1) {
    const row0 = r * size;
    const row1 = (r + 1) * size;
    for (let c = 0; c < size - 1; c += 1) {
      const v = modules[row0 + c];
      if (v === modules[row0 + c + 1] && v === modules[row1 + c] && v === modules[row1 + c + 1]) {
        penalty += 3;
      }
    }
  }

  // Rule 3: 1:1:3:1:1 finder-like pattern with 4 light modules on either side
  for (let r = 0; r < size; r += 1) {
    let windowBits = 0;
    const rowOffset = r * size;
    for (let c = 0; c < size; c += 1) {
      windowBits = ((windowBits << 1) & 0x7ff) | modules[rowOffset + c];
      if (c >= 10 && (windowBits === 0x05d || windowBits === 0x5d0)) {
        penalty += 40;
      }
    }
  }
  for (let c = 0; c < size; c += 1) {
    let windowBits = 0;
    for (let r = 0; r < size; r += 1) {
      windowBits = ((windowBits << 1) & 0x7ff) | modules[r * size + c];
      if (r >= 10 && (windowBits === 0x05d || windowBits === 0x5d0)) {
        penalty += 40;
      }
    }
  }

  // Rule 4: Dark/light module balance
  let darkCount = 0;
  const total = size * size;
  for (let i = 0; i < total; i += 1) darkCount += modules[i];
  const pct = (darkCount * 100) / total;
  const prev5 = Math.floor(pct / 5) * 5;
  const next5 = Math.ceil(pct / 5) * 5;
  const k = Math.min(Math.abs(prev5 - 50) / 5, Math.abs(next5 - 50) / 5);
  penalty += k * 10;

  return penalty;
}

function encodeQrMatrix(text, { ecl = 'L' } = {}) {
  if (typeof text !== 'string' || text.length === 0) return null;
  const eclKey = typeof ecl === 'string' ? ecl.toUpperCase() : 'L';
  const eclEntry = ECL_CONFIG[eclKey] || ECL_CONFIG.L;
  const utf8Bytes = Buffer.from(text, 'utf8');
  if (utf8Bytes.length === 0) return null;

  const selected = selectVersion(utf8Bytes.length, eclEntry);
  if (!selected) return null;

  const { version, totalDataCodewords, blockSpecs } = selected;
  const size = 17 + 4 * version;
  const dataCodewords = buildDataCodewords(utf8Bytes, version, totalDataCodewords);
  const allCodewords = interleaveBlocks(dataCodewords, blockSpecs);

  const { modules: baseModules, isFunction } = drawFunctionPatterns(version, size, eclEntry.formatBits);
  placeCodewords(baseModules, isFunction, size, allCodewords);

  let bestMask = 0;
  let bestPenalty = Infinity;
  let bestModules = null;

  for (let mask = 0; mask < 8; mask += 1) {
    const candidate = applyMask(baseModules, isFunction, size, eclEntry.formatBits, mask);
    const score = computePenalty(candidate, size);
    if (score < bestPenalty) {
      bestPenalty = score;
      bestMask = mask;
      bestModules = candidate;
    }
  }

  const rows = new Array(size);
  for (let r = 0; r < size; r += 1) {
    const row = new Array(size);
    const rowOffset = r * size;
    for (let c = 0; c < size; c += 1) {
      row[c] = bestModules[rowOffset + c];
    }
    rows[r] = row;
  }

  return {
    version,
    size,
    ecl: eclEntry === ECL_CONFIG.M ? 'M' : 'L',
    mask: bestMask,
    modules: rows,
    isDark(r, c) {
      return r >= 0 && r < size && c >= 0 && c < size && rows[r][c] === 1;
    },
  };
}

function encodeQrSvg(text, { margin = 4, ecl = 'L' } = {}) {
  const matrix = encodeQrMatrix(text, { ecl });
  if (!matrix) return null;
  const safeMargin = Number.isInteger(margin) && margin >= 0 ? margin : 4;
  const { version, size, modules } = matrix;
  const totalSize = size + safeMargin * 2;
  const segments = [];

  for (let r = 0; r < size; r += 1) {
    const row = modules[r];
    let c = 0;
    while (c < size) {
      if (row[c] === 1) {
        const start = c;
        while (c < size && row[c] === 1) c += 1;
        const runLen = c - start;
        segments.push(`M${start + safeMargin} ${r + safeMargin}h${runLen}v1h-${runLen}z`);
      } else {
        c += 1;
      }
    }
  }

  return {
    version,
    size,
    margin: safeMargin,
    viewBox: `0 0 ${totalSize} ${totalSize}`,
    path: segments.join(''),
  };
}

module.exports = {
  encodeQrMatrix,
  encodeQrSvg,
};
