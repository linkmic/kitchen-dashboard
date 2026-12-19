// Wall tablet (and the heating page on a phone): scale the fixed canvas to the screen, and fetch new data every minute without
// reloading the page (a reload could come back zoomed in, and it blinks).
//
// The layout is drawn on a canvas 1000px high and at least 1600px wide (16:10). A wider screen
// (the Tab A7 is 1334x800, 5:3) widens the canvas instead of leaving bands at the sides. The
// layout viewport (clientWidth/Height) is used, not innerWidth, which changes with browser zoom.
function fit() {
  if (!document.body.classList.contains('tablet')) return;   // the phone layout flows normally
  var de = document.documentElement;
  var w = de.clientWidth || window.innerWidth, h = de.clientHeight || window.innerHeight;
  var cw = Math.min(1800, Math.max(1600, 1000 * w / h));
  var s = Math.min(w / cw, h / 1000);
  var sheet = document.querySelector('.sheet');
  sheet.style.width = cw + 'px';
  sheet.style.transform = 'scale(' + s + ')';
  sheet.style.left = Math.max(0, (w - cw * s) / 2) + 'px';
  sheet.style.top = Math.max(0, (h - 1000 * s) / 2) + 'px';
}
window.addEventListener('resize', fit);
window.addEventListener('load', fit);
setTimeout(fit, 500); // Fully Kiosk can hide the system bars just after load
fit();

// A page can hold off updates while someone is using it (window.holdUpdatesUntil, ms).
// If the stylesheet changed (a new version deployed), or fetching fails 10 times in a row,
// reload properly.
var updateFails = 0;
function refreshSheet() {
  return fetch(location.href, {cache: 'no-store'}).then(function (r) {
    if (!r.ok) throw new Error(r.status);
    return r.text();
  }).then(function (html) {
    var doc = new DOMParser().parseFromString(html, 'text/html');
    var css = doc.querySelector('link[rel=stylesheet]'), mine = document.querySelector('link[rel=stylesheet]');
    if (css && mine && css.getAttribute('href') !== mine.getAttribute('href')) { location.reload(); return; }
    var fresh = doc.querySelector('.sheet');
    if (!fresh) throw new Error('no sheet');
    if (Date.now() < (window.holdUpdatesUntil || 0)) return;
    document.querySelector('.sheet').innerHTML = fresh.innerHTML;
    updateFails = 0;
    fit();
  });
}
setInterval(function () {
  if (Date.now() < (window.holdUpdatesUntil || 0)) return;
  refreshSheet().catch(function () { if (++updateFails >= 10) location.reload(); });
}, 60000);
