/* Shared three-position appearance; independent from monitoring requests. */
(() => {
  'use strict';
  const key = 'hnsp-monitor.appearance.v1';
  let theme = 'black';
  const choices = [['light', 'Claro'], ['blue', 'Azul'], ['black', 'Preto']];
  try {
    const saved = localStorage.getItem(key);
    if (choices.some(([value]) => value === saved)) theme = saved;
  } catch {}
  function apply() {
    document.documentElement.dataset.appearance = theme;
    document.querySelectorAll('[data-appearance-picker]').forEach(picker => {
      picker.dataset.position = theme;
      picker.querySelector('.theme-label').textContent = choices.find(([value]) => value === theme)[1];
      picker.querySelectorAll('[data-theme-choice]').forEach(button => {
        button.setAttribute('aria-pressed', String(button.dataset.themeChoice === theme));
      });
    });
  }
  apply();
  document.addEventListener('DOMContentLoaded', () => {
    document.querySelectorAll('[data-appearance-toggle]').forEach(original => {
      const picker = document.createElement('div');
      picker.className = 'theme-picker';
      picker.setAttribute('data-appearance-picker', '');
      const track = document.createElement('div');
      track.className = 'theme-track';
      track.setAttribute('role', 'group');
      track.setAttribute('aria-label', 'Escolher tema: Claro, Azul ou Preto');
      for (const name of ['theme-stops', 'theme-thumb']) {
        const decoration = document.createElement('span');
        decoration.className = name;
        decoration.setAttribute('aria-hidden', 'true');
        track.appendChild(decoration);
      }
      choices.forEach(([value, label], index) => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'theme-position';
        button.dataset.themeChoice = value;
        button.setAttribute('aria-label', `Tema ${label}`);
        button.title = label;
        button.addEventListener('click', () => {
          theme = value;
          apply();
          try { localStorage.setItem(key, theme); } catch {}
          window.dispatchEvent(new Event('resize'));
        });
        button.addEventListener('keydown', event => {
          if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
          event.preventDefault();
          const next = event.key === 'Home' ? 0 : event.key === 'End' ? 2 :
            (index + (event.key === 'ArrowRight' ? 1 : 2)) % choices.length;
          const target = track.querySelectorAll('[data-theme-choice]')[next];
          target.focus();
          target.click();
        });
        track.appendChild(button);
      });
      const label = document.createElement('span');
      label.className = 'theme-label';
      picker.append(track, label);
      original.replaceWith(picker);
    });
    apply();
  });
})();
