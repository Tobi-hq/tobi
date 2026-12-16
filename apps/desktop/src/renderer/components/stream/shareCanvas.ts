/**
 * Canvas share-image generator and client-side file download utilities.
 *
 * Pure browser-canvas logic extracted from `shareImage.ts` to keep stream
 * grouping and share-card rendering cleanly separated.
 */

// ---------------------------------------------------------------------------
// File Download Helper
// ---------------------------------------------------------------------------

/** Triggers a browser download for a generated `Blob` and revokes its object URL. */
export function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

// ---------------------------------------------------------------------------
// Canvas Text & Geometry Helpers
// ---------------------------------------------------------------------------

function wrapCanvasText(
  ctx: CanvasRenderingContext2D,
  text: string,
  maxWidth: number,
  maxLines: number,
): string[] {
  const lines: string[] = [];
  for (const para of text.replace(/\r\n/g, '\n').split('\n')) {
    if (!para) {
      lines.push('');
      if (lines.length >= maxLines) break;
      continue;
    }
    let cur = '';
    for (const ch of Array.from(para)) {
      const test = cur + ch;
      if (cur && ctx.measureText(test).width > maxWidth) {
        lines.push(cur);
        cur = ch;
        if (lines.length >= maxLines) break;
      } else {
        cur = test;
      }
    }
    if (lines.length >= maxLines) break;
    if (cur) lines.push(cur);
    if (lines.length >= maxLines) break;
  }
  return lines.slice(0, maxLines);
}

function drawRoundedRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number,
): void {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Renders a shareable PNG card summarizing a prompt/response turn and downloads it. */
export function downloadShareImage(title: string, promptText: string, responseText: string): void {
  const width = 760;
  const padX = 40;
  const contentW = width - padX * 2;
  const scale = 2;

  const measureCanvas = document.createElement('canvas');
  const mctx = measureCanvas.getContext('2d');
  if (!mctx) return;

  mctx.font = '500 15px "Segoe UI", system-ui, -apple-system, sans-serif';
  const promptLines = promptText.trim()
    ? wrapCanvasText(mctx, promptText.trim(), contentW - 32, 24)
    : [];
  mctx.font = '400 15px "Segoe UI", system-ui, -apple-system, sans-serif';
  const respLines = wrapCanvasText(mctx, responseText.trim(), contentW, 120);

  const lineH = 24;
  const headerH = 68;
  const promptBoxH = promptLines.length > 0 ? promptLines.length * lineH + 28 : 0;
  const bodyH = Math.max(40, respLines.length * lineH);
  const footerH = 48;
  const totalH = Math.min(
    3800,
    headerH + (promptBoxH > 0 ? promptBoxH + 24 : 0) + bodyH + footerH + 32,
  );

  const canvas = document.createElement('canvas');
  canvas.width = width * scale;
  canvas.height = totalH * scale;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  ctx.scale(scale, scale);

  ctx.fillStyle = '#ffffff';
  ctx.fillRect(0, 0, width, totalH);

  ctx.fillStyle = '#111827';
  ctx.font = '600 17px "Segoe UI", system-ui, -apple-system, sans-serif';
  ctx.fillText((title || 'Tobi').slice(0, 64), padX, 42);
  ctx.strokeStyle = '#e5e7eb';
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(padX, headerH);
  ctx.lineTo(width - padX, headerH);
  ctx.stroke();

  let y = headerH + 24;
  if (promptLines.length > 0) {
    drawRoundedRect(ctx, padX, y, contentW, promptBoxH, 12);
    ctx.fillStyle = '#f3f4f6';
    ctx.fill();
    ctx.fillStyle = '#111827';
    ctx.font = '500 15px "Segoe UI", system-ui, -apple-system, sans-serif';
    let py = y + 28;
    for (const line of promptLines) {
      ctx.fillText(line, padX + 16, py);
      py += lineH;
    }
    y += promptBoxH + 24;
  }

  ctx.fillStyle = '#1f2937';
  ctx.font = '400 15px "Segoe UI", system-ui, -apple-system, sans-serif';
  for (const line of respLines) {
    if (y > totalH - footerH - 8) break;
    ctx.fillText(line, padX, y + 16);
    y += lineH;
  }

  ctx.strokeStyle = '#e5e7eb';
  ctx.beginPath();
  ctx.moveTo(padX, totalH - footerH);
  ctx.lineTo(width - padX, totalH - footerH);
  ctx.stroke();
  ctx.fillStyle = '#6b7280';
  ctx.font = '400 12px "Segoe UI", system-ui, -apple-system, sans-serif';
  ctx.fillText('Tobi · AI Agent Workbench', padX, totalH - 18);

  canvas.toBlob((blob) => {
    if (blob) downloadBlob(blob, 'tobi-share.png');
  }, 'image/png');
}
