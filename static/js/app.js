(function () {
  'use strict';

  var lenisInstance = null;
  var prefersReducedMotion =
    window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  function initLenis() {
    if (prefersReducedMotion || typeof window.Lenis !== 'function') return;
    lenisInstance = new window.Lenis({
      duration: 0.95,
      easing: function (t) {
        return Math.min(1, 1.001 - Math.pow(2, -10 * t));
      },
      smoothWheel: true,
      touchMultiplier: 1.35,
    });

    if (window.gsap && window.gsap.ticker) {
      window.gsap.ticker.add(function (time) {
        lenisInstance.raf(time * 1000);
      });
      window.gsap.ticker.lagSmoothing(0);
    } else {
      function raf(time) {
        lenisInstance.raf(time);
        requestAnimationFrame(raf);
      }
      requestAnimationFrame(raf);
    }
  }

  function initMotion() {
    if (prefersReducedMotion || !window.gsap) return;
    var gsap = window.gsap;

    // Staggered workspace panel entrance
    var panels = document.querySelectorAll('.mk-stagger');
    if (panels.length) {
      gsap.from(panels, {
        y: 12,
        opacity: 0,
        duration: 0.45,
        stagger: 0.045,
        ease: 'power3.out',
        clearProps: 'transform,opacity',
      });
    }

    // Draw SVG cashflow line smoothly
    var drawPaths = document.querySelectorAll('.mk-line-draw');
    drawPaths.forEach(function (path) {
      if (typeof path.getTotalLength !== 'function') return;
      var len = path.getTotalLength();
      gsap.fromTo(
        path,
        { strokeDasharray: len, strokeDashoffset: len },
        { strokeDashoffset: 0, duration: 1.05, ease: 'power3.out', clearProps: 'strokeDasharray,strokeDashoffset' }
      );
    });

    // Grow progress bars & bar chart columns
    var bars = document.querySelectorAll('.mk-bar-y');
    if (bars.length) {
      gsap.from(bars, {
        scaleY: 0,
        transformOrigin: 'bottom center',
        duration: 0.55,
        stagger: 0.025,
        ease: 'power3.out',
        clearProps: 'transform',
      });
    }

    var widths = document.querySelectorAll('.mk-bar-x');
    if (widths.length) {
      gsap.from(widths, {
        scaleX: 0,
        transformOrigin: 'left center',
        duration: 0.6,
        stagger: 0.03,
        ease: 'power3.out',
        clearProps: 'transform',
      });
    }
  }

  function initPasswordToggles() {
    document.querySelectorAll('[data-password-toggle]').forEach(function (btn) {
      if (btn.dataset.bound === '1') return;
      btn.dataset.bound = '1';
      btn.addEventListener('click', function () {
        var wrap = btn.closest('[data-password-field]');
        if (!wrap) return;
        var input = wrap.querySelector('input');
        if (!input) return;
        var isHidden = input.type === 'password';
        input.type = isHidden ? 'text' : 'password';
        btn.setAttribute('aria-pressed', isHidden ? 'true' : 'false');
        btn.setAttribute('aria-label', isHidden ? 'Hide password' : 'Show password');
        var eyeShow = btn.querySelector('[data-eye-show]');
        var eyeHide = btn.querySelector('[data-eye-hide]');
        if (eyeShow) eyeShow.classList.toggle('hidden', isHidden);
        if (eyeHide) eyeHide.classList.toggle('hidden', !isHidden);
      });
    });
  }

  function openModal(modalId) {
    var modal = document.getElementById(modalId);
    if (!modal) return;
    modal.classList.remove('hidden');
    if (lenisInstance) lenisInstance.stop();
    var card = modal.querySelector('.apple-card, .mk-surface');
    if (card && window.gsap && !prefersReducedMotion) {
      window.gsap.fromTo(
        card,
        { opacity: 0, y: 10, scale: 0.97 },
        { opacity: 1, y: 0, scale: 1, duration: 0.24, ease: 'power3.out', clearProps: 'transform,opacity' }
      );
    }
  }

  function closeModal(modalId) {
    var modal = document.getElementById(modalId);
    if (!modal) return;
    modal.classList.add('hidden');
    if (lenisInstance) lenisInstance.start();
  }

  function commitThemeDOM(mode, resolved) {
    var html = document.documentElement;
    html.classList.toggle('dark', resolved === 'dark');
    html.classList.toggle('light', resolved === 'light');
    localStorage.setItem('mykeep_theme', mode);
  }

  function runFallbackWave(direction, targetResolved, onMidpoint) {
    var curtain = document.createElement('div');
    curtain.className = 'mk-theme-wave-curtain';
    curtain.style.background =
      targetResolved === 'dark'
        ? 'linear-gradient(90deg, #09090B 0%, #09090B 82%, transparent 100%)'
        : 'linear-gradient(270deg, #F5F5F7 0%, #F5F5F7 82%, transparent 100%)';
    document.body.appendChild(curtain);

    var fromX = direction === 'to-dark' ? '-110%' : '110%';
    var toX = direction === 'to-dark' ? '110%' : '-110%';

    if (window.gsap) {
      var tl = window.gsap.timeline({
        onComplete: function () {
          curtain.remove();
        },
      });
      tl.fromTo(curtain, { x: fromX, opacity: 0.96 }, { x: '0%', duration: 0.3, ease: 'power2.in' })
        .call(onMidpoint)
        .to(curtain, { x: toX, opacity: 0.2, duration: 0.34, ease: 'power2.out' });
    } else {
      onMidpoint();
      curtain.remove();
    }
  }

  function applyTheme(mode) {
    var html = document.documentElement;
    var resolved =
      mode === 'system'
        ? window.matchMedia('(prefers-color-scheme: dark)').matches
          ? 'dark'
          : 'light'
        : mode;

    var currentResolved = html.classList.contains('dark') ? 'dark' : 'light';
    if (resolved === currentResolved || prefersReducedMotion) {
      commitThemeDOM(mode, resolved);
      return;
    }

    // Left -> Right when entering dark mode, Right -> Left when entering light mode
    var direction = resolved === 'dark' ? 'to-dark' : 'to-light';

    if (typeof document.startViewTransition === 'function') {
      html.setAttribute('data-theme-wave', direction);
      var transition = document.startViewTransition(function () {
        commitThemeDOM(mode, resolved);
      });
      transition.finished.finally(function () {
        html.removeAttribute('data-theme-wave');
      });
    } else {
      runFallbackWave(direction, resolved, function () {
        commitThemeDOM(mode, resolved);
      });
    }
  }

  function toggleTheme() {
    var html = document.documentElement;
    var next = html.classList.contains('dark') ? 'light' : 'dark';
    applyTheme(next);

    var themeSelect = document.querySelector('select[name="theme"]');
    if (themeSelect) themeSelect.value = next;

    var toggleUrl = document.body.dataset.themeToggleUrl;
    var csrfToken = document.body.dataset.csrfToken;
    var isAuthenticated = document.body.dataset.authenticated === '1';

    if (isAuthenticated && toggleUrl && csrfToken) {
      fetch(toggleUrl, {
        method: 'POST',
        headers: {
          'X-CSRFToken': csrfToken,
          'X-Requested-With': 'XMLHttpRequest',
        },
      }).catch(function () {});
    }
  }

  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape') {
      document.querySelectorAll('[data-modal-backdrop]:not(.hidden)').forEach(function (el) {
        closeModal(el.id);
      });
    }
  });

  function initConfirmPasswordValidation() {
    document.querySelectorAll('[data-confirm-password-form]').forEach(function (form) {
      var passInput = form.querySelector('#reg-password');
      var confirmInput = form.querySelector('#reg-confirm-password');
      var statusEl = form.querySelector('#password-match-status');
      var submitBtn = form.querySelector('#reg-submit-btn');
      if (!passInput || !confirmInput || !statusEl) return;

      function updateMatchState() {
        var p1 = passInput.value;
        var p2 = confirmInput.value;
        if (!p2) {
          statusEl.classList.add('hidden');
          statusEl.textContent = '';
          confirmInput.setCustomValidity('');
          if (submitBtn) submitBtn.disabled = false;
          return;
        }
        statusEl.classList.remove('hidden');
        if (p1 === p2) {
          statusEl.textContent = 'Passwords match';
          statusEl.className = 'text-[11px] font-medium whitespace-nowrap text-[#22C55E]';
          confirmInput.setCustomValidity('');
          if (submitBtn) submitBtn.disabled = false;
        } else {
          statusEl.textContent = 'Passwords do not match';
          statusEl.className = 'text-[11px] font-medium whitespace-nowrap text-[#EF4444]';
          confirmInput.setCustomValidity('Passwords do not match.');
          if (submitBtn) submitBtn.disabled = true;
        }
      }

      passInput.addEventListener('input', updateMatchState);
      confirmInput.addEventListener('input', updateMatchState);
      form.addEventListener('submit', function (e) {
        if (passInput.value !== confirmInput.value) {
          e.preventDefault();
          updateMatchState();
          confirmInput.focus();
        }
      });
    });
  }

  function initUpdateBanner() {
    var banner = document.getElementById('update-banner');
    if (!banner) return;
    var latest = banner.dataset.latestVersion;
    if (latest && localStorage.getItem('mykeep_dismissed_update') === latest) {
      banner.classList.add('hidden');
    }
  }

  function dismissUpdateBanner(version) {
    if (version) localStorage.setItem('mykeep_dismissed_update', version);
    var banner = document.getElementById('update-banner');
    if (banner) banner.classList.add('hidden');
  }

  function pollHealthUntilRestart(healthUrl, previousVersion, statusEl) {
    var attempts = 0;
    var sawDown = false;
    var maxAttempts = 48;

    function check() {
      attempts += 1;
      fetch(healthUrl, { cache: 'no-store' })
        .then(function (res) {
          if (!res.ok) throw new Error('not ready');
          return res.json();
        })
        .then(function (data) {
          var newVer = data && data.version ? data.version : '';
          if (sawDown || (newVer && previousVersion && newVer !== previousVersion)) {
            if (statusEl) statusEl.textContent = 'Update complete! Reloading MyKeep…';
            setTimeout(function () { window.location.reload(); }, 600);
            return;
          }
          if (attempts >= maxAttempts) {
            window.location.reload();
            return;
          }
          setTimeout(check, 2500);
        })
        .catch(function () {
          sawDown = true;
          if (statusEl) statusEl.textContent = 'Container restarting with new build…';
          if (attempts < maxAttempts) setTimeout(check, 2500);
          else window.location.reload();
        });
    }
    setTimeout(check, 2500);
  }

  function triggerAppUpdate() {
    var modal = document.getElementById('update-modal');
    if (!modal) return;

    var applyUrl = modal.dataset.applyUrl;
    var healthUrl = modal.dataset.healthUrl;
    var webhookConfigured = modal.dataset.webhookConfigured === '1';
    var currentVersion = modal.dataset.currentVersion || '';
    var csrfToken = document.body.dataset.csrfToken;

    var titleEl = document.getElementById('update-modal-title');
    var runningEl = document.getElementById('update-modal-running');
    var manualEl = document.getElementById('update-modal-manual');
    var manualMsgEl = document.getElementById('update-modal-manual-msg');
    var statusEl = document.getElementById('update-modal-status');

    openModal('update-modal');

    if (!webhookConfigured) {
      if (titleEl) titleEl.textContent = 'Update MyKeep';
      if (runningEl) runningEl.classList.add('hidden');
      if (manualEl) manualEl.classList.remove('hidden');
      return;
    }

    if (titleEl) titleEl.textContent = 'Updating MyKeep';
    if (manualEl) manualEl.classList.add('hidden');
    if (runningEl) runningEl.classList.remove('hidden');
    if (statusEl) statusEl.textContent = 'Triggering update tunnel…';

    fetch(applyUrl, {
      method: 'POST',
      headers: {
        'X-CSRFToken': csrfToken || '',
        'X-Requested-With': 'XMLHttpRequest',
      },
    })
      .then(function (res) {
        return res.json().then(function (data) {
          return { ok: res.ok && data.ok, message: data.message || '' };
        });
      })
      .then(function (result) {
        if (result.ok) {
          if (statusEl) statusEl.textContent = result.message || 'Pulling latest image and restarting…';
          pollHealthUntilRestart(healthUrl, currentVersion, statusEl);
        } else {
          if (runningEl) runningEl.classList.add('hidden');
          if (manualEl) manualEl.classList.remove('hidden');
          if (manualMsgEl && result.message) manualMsgEl.textContent = result.message;
        }
      })
      .catch(function () {
        if (statusEl) statusEl.textContent = 'Container restarting with new build…';
        pollHealthUntilRestart(healthUrl, currentVersion, statusEl);
      });
  }

  var deferredInstallPrompt = null;

  function initPWA() {
    if ('serviceWorker' in navigator) {
      navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch(function () {});
    }

    var installBtns = document.querySelectorAll('[data-pwa-install]');
    window.addEventListener('beforeinstallprompt', function (event) {
      event.preventDefault();
      deferredInstallPrompt = event;
      installBtns.forEach(function (b) { b.classList.remove('hidden'); });
    });

    window.addEventListener('appinstalled', function () {
      deferredInstallPrompt = null;
      installBtns.forEach(function (b) { b.classList.add('hidden'); });
    });
  }

  function installPWA() {
    if (!deferredInstallPrompt) return;
    deferredInstallPrompt.prompt();
    deferredInstallPrompt.userChoice.finally(function () {
      deferredInstallPrompt = null;
      document.querySelectorAll('[data-pwa-install]').forEach(function (b) {
        b.classList.add('hidden');
      });
    });
  }

  document.addEventListener('DOMContentLoaded', function () {
    initPasswordToggles();
    initConfirmPasswordValidation();
    initUpdateBanner();
    initPWA();
    initLenis();
    initMotion();
  });

  window.MyKeep = {
    applyTheme: applyTheme,
    toggleTheme: toggleTheme,
    openModal: openModal,
    closeModal: closeModal,
    initPasswordToggles: initPasswordToggles,
    triggerAppUpdate: triggerAppUpdate,
    dismissUpdateBanner: dismissUpdateBanner,
    installPWA: installPWA,
  };
  window.applyTheme = applyTheme;
  window.toggleTheme = toggleTheme;
  window.openModal = openModal;
  window.closeModal = closeModal;
  window.triggerAppUpdate = triggerAppUpdate;
  window.dismissUpdateBanner = dismissUpdateBanner;
  window.installPWA = installPWA;
})();
