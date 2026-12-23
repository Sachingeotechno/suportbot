// "Download as image" for the token card: draw it on a canvas, no libraries.
export function downloadTokenImage(title: string, code: string, lines: string[], color: string) {
  const w = 600, h = 220 + lines.length * 30;
  const cv = document.createElement("canvas");
  cv.width = w; cv.height = h;
  const g = cv.getContext("2d")!;
  g.fillStyle = "#ffffff"; g.fillRect(0, 0, w, h);
  g.fillStyle = color; g.fillRect(0, 0, w, 64);
  g.fillStyle = "#ffffff"; g.font = "bold 24px system-ui, sans-serif"; g.fillText(title.slice(0, 40), 24, 42);
  g.setLineDash([10, 6]); g.strokeStyle = "#10b981"; g.lineWidth = 3; g.strokeRect(20, 84, w - 40, 96);
  g.fillStyle = "#047857"; g.font = "14px system-ui, sans-serif"; g.fillText("TOKEN", 40, 112);
  g.fillStyle = "#064e3b"; g.font = "bold 40px ui-monospace, Menlo, monospace"; g.fillText(code, 40, 160);
  g.fillStyle = "#334155"; g.font = "18px system-ui, 'Noto Sans Devanagari', sans-serif";
  lines.forEach((l, i) => g.fillText(l.slice(0, 60), 24, 216 + i * 30));
  const a = document.createElement("a");
  a.download = `${code}.png`;
  a.href = cv.toDataURL("image/png");
  a.click();
}
