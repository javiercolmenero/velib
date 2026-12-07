const tabs = document.querySelectorAll('.app-tab[data-section]');
const sections = {
  dashboard: document.getElementById('section-dashboard'),
  eda: document.getElementById('section-eda'),
  modeling: document.getElementById('section-modeling'),
};

function activateSection(name) {
  if (!sections[name]) return;
  for (const [key, panel] of Object.entries(sections)) {
    panel.hidden = key !== name;
  }
  tabs.forEach(tab => {
    const active = tab.dataset.section === name;
    tab.classList.toggle('is-active', active);
    tab.setAttribute('aria-selected', String(active));
  });
  window.dispatchEvent(new CustomEvent('velib:sectionchange', { detail: { section: name } }));
}

tabs.forEach(tab => {
  tab.addEventListener('click', () => activateSection(tab.dataset.section));
});
