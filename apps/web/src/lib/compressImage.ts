/**
 * Shrink and re-encode a phone photo in the browser before upload.
 *
 * A 12 MP camera JPEG is 3–6 MB; at 2400 px on the long edge it is ~400–700 KB and still well
 * above what OCR needs. That cuts upload time on mobile data roughly 8×. Re-encoding through a
 * canvas also drops all EXIF metadata, including GPS, before the file leaves the phone
 * (the server strips it again; defence in depth).
 */
export async function compressImage(
  file: Blob,
  { maxEdge = 2400, quality = 0.85 }: { maxEdge?: number; quality?: number } = {},
): Promise<Blob> {
  // EXIF rotation is applied here, so portrait photos stay upright after metadata is dropped.
  const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
  try {
    const scale = Math.min(1, maxEdge / Math.max(bitmap.width, bitmap.height));
    const w = Math.round(bitmap.width * scale);
    const h = Math.round(bitmap.height * scale);

    if (typeof OffscreenCanvas !== "undefined") {
      const canvas = new OffscreenCanvas(w, h);
      const ctx = canvas.getContext("2d");
      if (!ctx) throw new Error("2D canvas unavailable");
      ctx.drawImage(bitmap, 0, 0, w, h);
      return await canvas.convertToBlob({ type: "image/jpeg", quality });
    }

    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("2D canvas unavailable");
    ctx.drawImage(bitmap, 0, 0, w, h);
    return await new Promise<Blob>((resolve, reject) =>
      canvas.toBlob((b) => (b ? resolve(b) : reject(new Error("encode failed"))), "image/jpeg", quality),
    );
  } finally {
    bitmap.close();
  }
}
