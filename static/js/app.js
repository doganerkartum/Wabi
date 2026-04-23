// LUMEN — small UI niceties
document.addEventListener('DOMContentLoaded', () => {
  // Auto-dismiss flash messages
  document.querySelectorAll('.flash').forEach((el) => {
    setTimeout(() => {
      el.style.transition = 'opacity .4s, transform .4s';
      el.style.opacity = '0';
      el.style.transform = 'translateX(20px)';
      setTimeout(() => el.remove(), 400);
    }, 3500);
  });

  // Dropzone visual state
  const dz = document.getElementById('dropzone');
  const fi = document.getElementById('fileInput');
  if (dz && fi) {
    fi.addEventListener('change', () => {
      if (fi.files && fi.files[0]) {
        dz.classList.add('has-file');
        dz.querySelector('.drop-inner strong').textContent = fi.files[0].name;
        dz.querySelector('.drop-inner span').textContent = 'Ready to upload';
      }
    });
  }
});
