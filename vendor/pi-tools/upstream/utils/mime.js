import { open } from 'node:fs/promises';
export async function detectSupportedImageMimeTypeFromFile(path) {
  const file = await open(path, 'r');
  try {
    const bytes = Buffer.alloc(16); await file.read(bytes, 0, bytes.length, 0);
    if (bytes.subarray(0, 8).equals(Buffer.from([137,80,78,71,13,10,26,10]))) return 'image/png';
    if (bytes[0] === 255 && bytes[1] === 216) return 'image/jpeg';
    if (bytes.toString('ascii',0,3) === 'GIF') return 'image/gif';
    if (bytes.toString('ascii',0,4) === 'RIFF' && bytes.toString('ascii',8,12) === 'WEBP') return 'image/webp';
    return null;
  } finally { await file.close(); }
}
