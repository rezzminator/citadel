// Where this window sits, reported to the engine so the next start opens it in the same place (POST /api/window).

/** The bounds the engine keeps: screen position, outer size and macOS full screen, from a `window` (or a stand-in). */
export function bounds(win) {
  const full = win.matchMedia('(display-mode: fullscreen)').matches || (win.outerWidth === win.screen.width && win.outerHeight === win.screen.height);
  return { x: win.screenX, y: win.screenY, w: win.outerWidth, h: win.outerHeight, fullscreen: full };
}

/** Reports on resize (debounced), every 2 s when the bounds changed (a move fires no event), and on pagehide.
 * `send(body, leaving)` resolves to false when it did not arrive: the same bounds are then sent again. */
export function report(win, send) {
  let sent = '';
  const now = (always) => {
    const body = bounds(win);
    const text = JSON.stringify(body);
    if (text === sent && !always) return;
    sent = text;
    Promise.resolve(send(body, always === true)).then((ok) => {
      if (ok === false && sent === text) sent = '';
    });
  };
  let timer = 0;
  win.addEventListener('resize', () => {
    win.clearTimeout(timer);
    timer = win.setTimeout(now, 500);
  });
  win.addEventListener('pagehide', () => now(true));
  return win.setInterval(now, 2000);
}
