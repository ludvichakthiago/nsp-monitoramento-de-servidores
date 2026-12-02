const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

function load(saved, blocked = false) {
  class Element {
    constructor() { this.dataset = {}; this.children = []; this.attributes = {}; this.events = {}; }
    setAttribute(key, value) { this.attributes[key] = value; }
    appendChild(child) { this.children.push(child); }
    append(...children) { this.children.push(...children); }
    replaceWith(child) { picker = child; }
    addEventListener(name, callback) { this.events[name] = callback; }
    click() { this.events.click(); }
    focus() { this.focused = true; }
    querySelectorAll() { return this.children.flatMap(child => [child, ...child.querySelectorAll()]).filter(child => child.dataset.themeChoice); }
    querySelector() { return this.children.find(child => child.className === 'theme-label'); }
  }
  let picker;
  const original = new Element();
  const root = new Element();
  let ready, redraws = 0;
  const document = {
    documentElement: root,
    createElement: () => new Element(),
    addEventListener: (_, callback) => { ready = callback; },
    querySelectorAll: selector => selector === '[data-appearance-toggle]' ? [original] : picker ? [picker] : [],
  };
  const context = {
    document,
    localStorage: {
      getItem: () => { if (blocked) throw Error('blocked'); return saved; },
      setItem: (_, value) => { if (blocked) throw Error('blocked'); saved = value; },
    },
    window: {dispatchEvent: () => { redraws++; }},
    Event: class {},
  };
  vm.runInNewContext(fs.readFileSync('static/appearance.js', 'utf8'), context);
  ready();
  return {root, picker, buttons: picker.querySelectorAll(), saved: () => saved, redraws: () => redraws};
}

test('three-position picker preserves existing preferences and defaults to black', () => {
  for (const [saved, expected] of [[null, 'black'], ['invalid', 'black'], ['black', 'black'], ['blue', 'blue'], ['light', 'light']]) {
    const ui = load(saved);
    assert.equal(ui.root.dataset.appearance, expected);
    assert.equal(ui.buttons.length, 3);
    assert.equal(ui.buttons.filter(button => button.attributes['aria-pressed'] === 'true').length, 1);
    assert.equal(ui.picker.dataset.position, expected);
  }
});

test('each choice persists, updates its label and redraws charts', () => {
  const ui = load('black');
  for (const [index, theme, label] of [[0, 'light', 'Claro'], [1, 'blue', 'Azul'], [2, 'black', 'Preto']]) {
    ui.buttons[index].click();
    assert.equal(ui.root.dataset.appearance, theme);
    assert.equal(ui.saved(), theme);
    assert.equal(ui.picker.querySelector().textContent, label);
  }
  assert.equal(ui.redraws(), 3);
});

test('keyboard choices wrap and work when storage is unavailable', () => {
  const ui = load(null, true);
  const press = (index, key) => ui.buttons[index].events.keydown({key, preventDefault() {}});
  press(0, 'ArrowLeft');
  assert.equal(ui.root.dataset.appearance, 'black');
  assert.equal(ui.buttons[2].focused, true);
  press(2, 'Home');
  assert.equal(ui.root.dataset.appearance, 'light');
  press(0, 'ArrowRight');
  assert.equal(ui.root.dataset.appearance, 'blue');
  press(1, 'End');
  assert.equal(ui.root.dataset.appearance, 'black');
});
