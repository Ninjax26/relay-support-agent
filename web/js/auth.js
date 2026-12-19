import { $, api, feedback, state } from './core.js';

$('google-login').onclick = async () => {
  $('google-login').disabled = true;
  $('auth-status').textContent = '';
  try {
    const result = await api('/api/session/google/start', {});
    location.assign(result.url);
  } catch (error) {
    $('auth-status').textContent = error.message;
    $('google-login').disabled = false;
  }
};
export async function startGuest() {
  $('guest-start').disabled = true;
  $('auth-status').textContent = 'Opening a guest workspace…';
  try {
    await api('/api/session/guest', {});
    location.replace(location.pathname);
  } catch (error) {
    $('auth-status').textContent = error.message;
    $('guest-start').disabled = false;
  }
}
$('guest-start').onclick = startGuest;
$('auth-toggle').onclick = () => {
  state.registering = !state.registering;
  $('auth-title').textContent = state.registering ? 'Create your Relay account' : 'Sign in to Relay';
  $('auth-submit').textContent = state.registering ? 'Create account' : 'Sign in';
  $('auth-toggle').textContent = state.registering ? 'Back to sign in' : 'Create an account';
  $('password').autocomplete = state.registering ? 'new-password' : 'current-password';
  $('auth-hint').hidden = !state.registering;
  $('username-hint').hidden = !state.registering;
  $('auth-status').textContent = '';
};
$('auth-form').onsubmit = async event => {
  event.preventDefault();
  $('auth-submit').disabled = true;
  $('auth-toggle').disabled = true;
  $('auth-status').textContent = '';
  try {
    await api(state.registering ? '/api/session/register' : '/api/session/login', {
      username: $('username').value,
      password: $('password').value
    });
    $('password').value = '';
    location.reload();
  } catch (error) {
    $('auth-status').textContent = error.message;
    $('auth-submit').disabled = false;
    $('auth-toggle').disabled = false;
  }
};
$('sign-out').onclick = async () => {
  $('sign-out').disabled = true;
  try {
    await api('/api/session/logout', {});
    location.reload();
  } catch (error) {
    feedback(error.message, true);
    $('sign-out').disabled = false;
  }
};
