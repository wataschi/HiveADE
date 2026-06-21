/**
 * Підготовка зображень для відправки агенту.
 *
 * Скріншоти з буфера обміну часто PNG 4K+ — стискаємо на клієнті,
 * щоб не роздувати запит (base64 у JSON) і контекст vision-моделі:
 * downscale до MAX_DIM по більшій стороні + JPEG.
 */

export const MAX_IMAGES_PER_MESSAGE = 4;

const MAX_DIM = 1568;
const JPEG_QUALITY = 0.85;

/**
 * Стиснути файл-зображення у base64 data URL.
 * PNG зі прозорістю конвертується в JPEG на білому тлі —
 * для скріншотів це безпечно і дає в рази менший розмір.
 *
 * @param {File|Blob} file
 * @returns {Promise<{dataUrl: string, name: string}>}
 */
export async function compressImage(file) {
  const bitmap = await createImageBitmap(file);
  try {
    const scale = Math.min(1, MAX_DIM / Math.max(bitmap.width, bitmap.height));
    const width = Math.max(1, Math.round(bitmap.width * scale));
    const height = Math.max(1, Math.round(bitmap.height * scale));

    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, width, height);
    ctx.drawImage(bitmap, 0, 0, width, height);

    return {
      dataUrl: canvas.toDataURL("image/jpeg", JPEG_QUALITY),
      name: file.name || "screenshot.jpg",
    };
  } finally {
    bitmap.close();
  }
}

/**
 * Витягнути файли-зображення з clipboard/drop подій.
 * @param {DataTransfer|null} dt
 * @returns {File[]}
 */
export function imageFilesFromDataTransfer(dt) {
  if (!dt) return [];
  const files = [];
  for (const item of dt.items ?? []) {
    if (item.kind === "file" && item.type.startsWith("image/")) {
      const f = item.getAsFile();
      if (f) files.push(f);
    }
  }
  return files;
}
