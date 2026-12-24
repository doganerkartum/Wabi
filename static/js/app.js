document.querySelectorAll('.filters select').forEach(select => {
  select.addEventListener('change', () => select.form.requestSubmit());
});

const input = document.querySelector('#fileInput');
input?.addEventListener('change', () => {
  document.querySelector('.drop-inner strong').textContent = input.files[0]?.name || 'Drop image here';
});

const note = document.querySelector('[name="note"]');
note?.form.addEventListener('submit', event => {
  if (event.submitter?.value === 'changes' && !note.value.trim()) {
    event.preventDefault();
    note.setCustomValidity('Describe the changes needed.');
    note.reportValidity();
  }
});
note?.addEventListener('input', () => note.setCustomValidity(''));
document.querySelectorAll('.flash.success').forEach(item => setTimeout(() => item.remove(), 4000));
