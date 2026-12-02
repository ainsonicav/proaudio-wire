/* 방문 통계 · Google Analytics 4 (프로오디오뉴스, 2026-12-03)
   각 페이지 <head>에 <script src="js/analytics.js" defer></script> 한 줄만 넣으면 동작한다.
   수집 이벤트: page_view, contact_tel, contact_mail, contact_sms, contact_kakao,
   form_submit(전 페이지 폼 제출 시도), generate_lead(index.html 문의 접수 성공). */
(function () {
  var ID = 'G-RYF34P2TPB';
  window.dataLayer = window.dataLayer || [];
  if (typeof window.gtag !== 'function') {
    window.gtag = function () { window.dataLayer.push(arguments); };
  }
  var s = document.createElement('script');
  s.async = true;
  s.src = 'https://www.googletagmanager.com/gtag/js?id=' + ID;
  document.head.appendChild(s);
  window.gtag('js', new Date());
  // 광고·분석용 쿠키는 익명 통계 목적으로만 쓴다.
  window.gtag('config', ID, { anonymize_ip: true });

  window.ainTrack = function (name, params) {
    try { window.gtag('event', name, params || {}); } catch (e) {}
  };

  // 전화·메일·문자·카톡 링크 클릭
  document.addEventListener('click', function (e) {
    var a = e.target && e.target.closest ? e.target.closest('a') : null;
    if (!a) return;
    var href = a.getAttribute('href') || '';
    var label = (a.textContent || '').trim().slice(0, 40);
    if (href.indexOf('tel:') === 0) window.ainTrack('contact_tel', { label: label });
    else if (href.indexOf('mailto:') === 0) window.ainTrack('contact_mail', { label: label });
    else if (href.indexOf('sms:') === 0) window.ainTrack('contact_sms', { label: label });
    else if (a.hasAttribute('data-kakao')) window.ainTrack('contact_kakao', { label: label });
  });

  // 문의 폼 제출 시도(접수 성공은 페이지 스크립트가 generate_lead로 따로 보낸다)
  document.addEventListener('submit', function (e) {
    var f = e.target;
    if (!f || f.tagName !== 'FORM') return;
    window.ainTrack('form_submit', {
      form_id: f.id || '',
      form_name: f.getAttribute('name') || ''
    });
  }, true);
})();
