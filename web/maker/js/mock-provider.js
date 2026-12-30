/* Static, same-origin placeholder page. Displays query text only via textContent. */
(function () {
  var p = new URLSearchParams(location.search);
  var title = (p.get('title') || 'Untitled sample').slice(0, 160);
  var author = (p.get('author') || 'Invented author').slice(0, 120);
  var provider = (p.get('provider') || 'Sample library').slice(0, 30);
  var role = p.get('role') === 'player' ? 'player' : 'title';
  document.getElementById('provider').textContent = provider.toUpperCase() + ' · SAMPLE';
  document.getElementById('title').textContent = title;
  document.getElementById('author').textContent = author;
  var body = document.getElementById('roleBody');
  if (role === 'player') {
    body.innerHTML = '<div class="player"><div class="visual" aria-hidden="true">' + [18, 38, 56, 30, 64, 44, 22, 52, 72, 33, 48, 24, 60, 38, 16].map(function (h) { return '<i style="height:' + h + 'px"></i>'; }).join('') + '</div><p>Sample player placeholder. A real provider loan would open in the provider’s own player; no playable borrowed audio exists here.</p></div><span class="status">SIMULATED ON LOAN · OPENED PROVIDER PLAYER PLACEHOLDER</span><h2>This is where listening would continue.</h2><p>In a live integration, this explicit navigation would go to the approved provider player. Maker would not proxy the stream, save it or offer it for import.</p><ul><li>No library login or token is requested.</li><li>No audio is embedded on this page.</li><li>Maker’s editor accepts only authorized local files.</li></ul>';
  } else {
    body.innerHTML = '<span class="status">SIMULATED TITLE PAGE</span><h2>Availability starts with the title.</h2><p>In a live integration, a hold would open the provider’s title page so the member can manage it there. This placeholder demonstrates the hand-off only.</p><ul><li>Due dates and hold positions in the library view are invented.</li><li>Nothing shown here reflects real availability.</li><li>No borrowed or eligible item is imported directly from the library.</li></ul>';
  }
})();
