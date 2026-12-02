(() => {
  const frames = [
    [0, [20, 29, 58], [49, 48, 82], 1],
    [5, [37, 43, 76], [100, 77, 105], 1],
    [7, [170, 205, 227], [250, 216, 178], 0],
    [12, [144, 198, 228], [226, 239, 231], 0],
    [16, [171, 205, 221], [244, 225, 198], 0],
    [18, [168, 151, 184], [245, 180, 139], .15],
    [20, [35, 43, 78], [82, 63, 103], 1],
    [24, [20, 29, 58], [49, 48, 82], 1],
  ];
  function skyAt(hour) {
    hour = ((hour % 24) + 24) % 24;
    const index = frames.findIndex(frame => frame[0] > hour);
    const a = frames[index - 1], b = frames[index];
    const fraction = (hour - a[0]) / (b[0] - a[0]);
    const t = fraction * fraction * (3 - 2 * fraction);
    const mix = (x, y) => x + (y - x) * t;
    const top = a[1].map((v, i) => Math.round(mix(v, b[1][i])));
    const bottom = a[2].map((v, i) => Math.round(mix(v, b[2][i])));
    const luminance = color => color.map(v => {
      v /= 255;
      return v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4;
    }).reduce((sum, v, i) => sum + v * [.2126, .7152, .0722][i], 0);
    const light = [top, bottom].map(luminance);
    const whiteContrast = 1.05 / (Math.max(...light) + .05);
    const blackContrast = (Math.min(...light) + .05) / .05;
    return {top, bottom, night: mix(a[3], b[3]), ink: whiteContrast > blackContrast ? '#ffffff' : '#101820'};
  }
  function update() {
    const card = document.querySelector('.bento-capture');
    if (!card) return;
    const now = new Date();
    const hour = now.getHours() + now.getMinutes() / 60 + now.getSeconds() / 3600;
    const sky = skyAt(hour);
    card.style.setProperty('--sky-top', `rgb(${sky.top.join(',')})`);
    card.style.setProperty('--sky-bottom', `rgb(${sky.bottom.join(',')})`);
    card.style.setProperty('--sky-ink', sky.ink);
    card.style.setProperty('--sky-night', sky.night);
    card.style.setProperty('--sky-day', 1 - sky.night);
    card.dataset.sky = hour >= 7 && hour < 18 ? 'day' : hour >= 20 || hour < 5 ? 'night' : 'twilight';
  }
  window.MessageHubCaptureSky = {skyAt, update};
  document.addEventListener('DOMContentLoaded', () => {
    update();
    setInterval(update, 60000);
  }, {once: true});
  document.addEventListener('visibilitychange', () => { if (!document.hidden) update(); });
})();
