/**
 * Client-side JPEG resizing that preserves the original APP1 EXIF segment
 * (GPS coordinates, capture timestamp, camera make/model) while resetting
 * IFD0 Orientation (tag 0x0112) to 1 so backend Pillow does not double-rotate.
 */

export interface ResizeResult {
  file: File;
  resized: boolean;
  originalBytes: number;
  finalBytes: number;
}

function extractExifApp1(buffer: ArrayBuffer): Uint8Array | null {
  const view = new DataView(buffer);
  if (view.byteLength < 4 || view.getUint16(0, false) !== 0xffd8) return null;
  let offset = 2;
  while (offset + 4 <= view.byteLength) {
    const marker = view.getUint16(offset, false);
    if (marker === 0xffda || marker === 0xffd9) break;
    if ((marker & 0xff00) !== 0xff00) break;
    const length = view.getUint16(offset + 2, false);
    if (length < 2 || offset + 2 + length > view.byteLength) break;
    if (marker === 0xffe1 && length >= 8) {
      const sig =
        String.fromCharCode(
          view.getUint8(offset + 4),
          view.getUint8(offset + 5),
          view.getUint8(offset + 6),
          view.getUint8(offset + 7),
        ) +
        view.getUint8(offset + 8) +
        view.getUint8(offset + 9);
      if (sig === 'Exif00') {
        return new Uint8Array(buffer.slice(offset, offset + 2 + length));
      }
    }
    offset += 2 + length;
  }
  return null;
}

function resetExifOrientation(app1: Uint8Array): Uint8Array {
  const copy = new Uint8Array(app1);
  if (copy.byteLength < 18) return copy;
  const view = new DataView(copy.buffer, copy.byteOffset, copy.byteLength);
  // TIFF header starts at offset 10 (after FF E1 LL LL 'Exif\0\0')
  const tiffStart = 10;
  const byteOrder = view.getUint16(tiffStart, false);
  const littleEndian = byteOrder === 0x4949;
  if (!littleEndian && byteOrder !== 0x4d4d) return copy;
  if (view.getUint16(tiffStart + 2, littleEndian) !== 0x002a) return copy;
  const ifdOffset = view.getUint32(tiffStart + 4, littleEndian);
  const ifdStart = tiffStart + ifdOffset;
  if (ifdStart + 2 > copy.byteLength) return copy;
  const count = view.getUint16(ifdStart, littleEndian);
  for (let i = 0; i < count; i += 1) {
    const entry = ifdStart + 2 + i * 12;
    if (entry + 12 > copy.byteLength) break;
    const tag = view.getUint16(entry, littleEndian);
    if (tag === 0x0112) {
      // Orientation tag (SHORT = 3, count = 1) -> set to 1 (normal)
      view.setUint16(entry + 8, 1, littleEndian);
      break;
    }
  }
  return copy;
}

function injectExifApp1(jpegBytes: ArrayBuffer, app1: Uint8Array): Blob {
  const view = new DataView(jpegBytes);
  if (view.byteLength < 4 || view.getUint16(0, false) !== 0xffd8) {
    return new Blob([jpegBytes], { type: 'image/jpeg' });
  }
  const rest = new Uint8Array(jpegBytes, 2);
  const soi = new Uint8Array([0xff, 0xd8]);
  return new Blob([soi, app1.slice(), rest], { type: 'image/jpeg' });
}

export async function resizeImagePreservingExif(
  file: File,
  maxDim = 1600,
  quality = 0.84,
): Promise<ResizeResult> {
  const originalBytes = file.size;
  const lowerName = file.name.toLowerCase();
  const isJpeg =
    file.type === 'image/jpeg' || lowerName.endsWith('.jpg') || lowerName.endsWith('.jpeg');
  const isImage =
    file.type.startsWith('image/') ||
    isJpeg ||
    lowerName.endsWith('.png') ||
    lowerName.endsWith('.webp');

  if (!isImage || typeof document === 'undefined' || typeof createImageBitmap === 'undefined') {
    return { file, resized: false, originalBytes, finalBytes: originalBytes };
  }

  try {
    const rawBuf = isJpeg ? await file.arrayBuffer() : null;
    const exifSeg = rawBuf ? extractExifApp1(rawBuf) : null;
    const cleanExif = exifSeg ? resetExifOrientation(exifSeg) : null;

    const bitmap = await createImageBitmap(file, { imageOrientation: 'from-image' } as any);
    const { width, height } = bitmap;
    const maxSide = Math.max(width, height);
    const needsResize = maxSide > maxDim;

    if (!needsResize && originalBytes < 900 * 1024) {
      bitmap.close();
      return { file, resized: false, originalBytes, finalBytes: originalBytes };
    }

    const scale = needsResize ? maxDim / maxSide : 1;
    const targetW = Math.max(1, Math.round(width * scale));
    const targetH = Math.max(1, Math.round(height * scale));

    const canvas = document.createElement('canvas');
    canvas.width = targetW;
    canvas.height = targetH;
    const ctx = canvas.getContext('2d');
    if (!ctx) {
      bitmap.close();
      return { file, resized: false, originalBytes, finalBytes: originalBytes };
    }
    ctx.drawImage(bitmap, 0, 0, targetW, targetH);
    bitmap.close();

    const encodedBlob = await new Promise<Blob | null>((resolve) =>
      canvas.toBlob(resolve, 'image/jpeg', quality),
    );
    if (!encodedBlob) {
      return { file, resized: false, originalBytes, finalBytes: originalBytes };
    }

    const finalBlob = cleanExif
      ? injectExifApp1(await encodedBlob.arrayBuffer(), cleanExif)
      : encodedBlob;

    if (finalBlob.size >= originalBytes && !needsResize) {
      return { file, resized: false, originalBytes, finalBytes: originalBytes };
    }

    const nextName = file.name.replace(/\.(png|webp|jpeg|jpg)$/i, '') + '.jpg';
    const nextFile = new File([finalBlob], nextName, {
      type: 'image/jpeg',
      lastModified: file.lastModified,
    });
    return {
      file: nextFile,
      resized: true,
      originalBytes,
      finalBytes: nextFile.size,
    };
  } catch {
    return { file, resized: false, originalBytes, finalBytes: originalBytes };
  }
}
