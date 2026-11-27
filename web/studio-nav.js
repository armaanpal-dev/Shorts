'use strict';
// The creator studio shares the processing origin, including on Vercel.
for (const link of document.querySelectorAll('[data-studio-path]')) {
  link.href = '/studio/app' + (link.dataset.studioPath || '');
}
