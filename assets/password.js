// Reveal just the chosen field. Restore password semantics before submission or leaving the page.
(() => {
  'use strict';
  for(const input of document.querySelectorAll('input[type=password]')){
    const label=input.closest('label');
    if(!label)continue;
    const field=document.createElement('div'), box=document.createElement('div');
    field.className='field';box.className='password-box';
    input.id ||= 'field-'+input.name;
    label.htmlFor=input.id;label.classList.remove('field');
    label.replaceWith(field);field.append(label,box);
    const toggle=document.createElement('button');
    toggle.type='button';toggle.setAttribute('aria-controls',input.id);
    const describe=()=>{
      const action=input.type==='password'?'显示':'隐藏';
      toggle.textContent=action;toggle.setAttribute('aria-label',action+label.textContent.trim());
    };
    const mask=()=>{input.type='password';describe();};
    toggle.onclick=()=>{input.type=input.type==='password'?'text':'password';describe();};
    box.append(input,toggle);describe();
    input.form.addEventListener('submit',mask,true);
    window.addEventListener('pagehide',mask);
    document.addEventListener('visibilitychange',()=>{if(document.hidden)mask();});
  }
})();
