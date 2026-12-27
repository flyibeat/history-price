// Login preferences are local to this origin. Only the browser password manager can save a password.
(() => {
  'use strict';
  const form = document.getElementById('login-form');
  const account = form.elements.username;
  const rememberAccount = document.getElementById('remember-account');
  const rememberPassword = document.getElementById('remember-password');
  const hint = document.getElementById('remember-hint');
  const error = document.getElementById('login-error');
  const invalidLogin = error.textContent;
  const key = 'pricebook:login-name';
  const canSave = window.isSecureContext && typeof window.PasswordCredential === 'function' &&
    typeof navigator.credentials?.store === 'function';

  try {
    const name = localStorage.getItem(key);
    if (name && name.length <= account.maxLength) {
      if (!account.value) account.value = name;
      rememberAccount.checked = account.value === name;
    }
  } catch {
    rememberAccount.disabled = true;
  }
  rememberAccount.addEventListener('change', () => {
    if (rememberAccount.checked) return;
    rememberPassword.checked = false;
    try { localStorage.removeItem(key); } catch { /* Site storage is blocked. */ }
  });

  rememberPassword.disabled = !canSave;
  if (!canSave) {
    hint.textContent = window.isSecureContext
      ? '如需保存密码，请使用浏览器自带的密码管理器。'
      : '请通过 HTTPS 或本机地址访问，才能请求浏览器保存密码。';
  }
  rememberPassword.addEventListener('change', () => {
    if (rememberPassword.checked && !rememberAccount.disabled) rememberAccount.checked = true;
  });
  document.getElementById('login-options').hidden = false;

  function showError(message) {
    form.elements.password.value = '';
    form.inert = false;
    form.removeAttribute('aria-busy');
    error.textContent = message;
    error.hidden = false;
    form.elements.password.focus();
  }

  form.addEventListener('submit', async event => {
    // Ordinary sign-in (including browsers without JavaScript) remains a normal form POST.
    const savePassword = canSave && rememberPassword.checked;
    const saveName = !rememberAccount.disabled && rememberAccount.checked;
    if (!saveName && !savePassword) return;
    event.preventDefault();
    if (form.inert) return;
    const data = new FormData(form);
    form.inert = true;
    form.setAttribute('aria-busy', 'true');
    error.hidden = true;
    let result;
    try {
      const response = await fetch(form.action, {
        method: 'POST', body: data, headers: { Accept: 'application/json' },
        mode: 'same-origin', redirect: 'error'
      });
      if (response.status === 400) return showError(invalidLogin);
      if (response.status === 429) return showError('登录失败次数较多，请在五分钟后重试。');
      if (response.status === 403) return showError('登录页面已过期，请刷新后重试。');
      if (!response.ok) throw new Error();
      result = await response.json();
      if (!result.username || !result.next || new URL(result.next, location.href).origin !== location.origin) {
        throw new Error();
      }
    } catch {
      return showError('登录状态未确认，请刷新页面后重试。');
    }

    // Save only the authenticated username. A denied save must not retry or cancel sign-in.
    if (saveName) {
      try { localStorage.setItem(key, result.username); } catch { /* Optional preference. */ }
    }
    if (savePassword) {
      try {
        account.value = result.username;
        await navigator.credentials.store(new PasswordCredential(form));
      } catch { /* The browser or user may decline. */ }
    }
    form.elements.password.value = '';
    location.replace(result.next);
  });
})();
