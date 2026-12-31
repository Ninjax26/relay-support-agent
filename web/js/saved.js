// Recorded runs of the live model. Visitors can read them without a key; nothing here can be approved.
import { $, element, feedback, setView, state } from './core.js';
import { render } from './render.js';

const date = value => new Date(value + 'T00:00:00').toLocaleDateString(undefined, {day: 'numeric', month: 'long', year: 'numeric'});

export function openSaved(run) {
  // Stop following the previous case, so its next update cannot replace this one.
  state.watchGeneration++;
  state.activeStream?.close();
  state.activeStream = null;
  render(run);
  setView('case');
  feedback('');
  window.scrollTo(0, 0);
  $('case-account').focus({preventScroll: true});
}

export async function loadSaved() {
  const response = await fetch(new URL('../saved-runs.json', import.meta.url));
  if (!response.ok) return;
  const runs = await response.json();
  $('saved-lead').textContent = `Unedited replies and steps from Gemini 3.1 Flash-Lite, recorded on ${date(runs[0].saved.recorded)}.`;
  $('saved-list').replaceChildren(...runs.map(run => {
    const item = element('li'), button = element('button');
    button.type = 'button';
    button.append(element('strong', run.saved.title), element('span', run.saved.note));
    button.onclick = () => openSaved(run);
    item.append(button);
    return item;
  }));
  $('saved-runs').hidden = false;
}
