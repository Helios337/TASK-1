(() => {
  const log = document.getElementById('log');
  const form = document.getElementById('chat-form');
  if (!log || !form) return;

  const input = document.getElementById('input');
  const sendBtn = document.getElementById('send');
  const mic = document.getElementById('mic');
  const voiceToggle = document.getElementById('voice-toggle');
  const ticketList = document.getElementById('ticket-list');
  const ticketCount = document.getElementById('ticket-count');
  const ticketEmpty = document.getElementById('ticket-empty');
  const agentAvatar = document.getElementById('agent-avatar');
  const agentName = document.getElementById('agent-name');
  const agentStatus = document.getElementById('agent-status');

  let busy = false;
  let current = null;
  let turnText = '';
  let voiceOut = localStorage.getItem('ava-voice') === 'on';
  let held = log.dataset.held === 'yes';
  let lastId = Number(log.dataset.lastId);
  let checking = false;

  const scroll = () => { log.scrollTop = log.scrollHeight; };

  function agentBubble(typing) {
    const wrap = document.createElement('div');
    wrap.className = 'msg agent';
    const bubble = document.createElement('div');
    bubble.className = 'bubble' + (typing ? ' typing' : '');
    if (typing) {
      const dots = document.createElement('span');
      dots.className = 'dots';
      dots.innerHTML = '<i></i><i></i><i></i>';
      bubble.appendChild(dots);
    }
    wrap.appendChild(bubble);
    log.appendChild(wrap);
    scroll();
    return { wrap, bubble, text: '' };
  }

  function userBubble(text) {
    const wrap = document.createElement('div');
    wrap.className = 'msg user';
    const bubble = document.createElement('div');
    bubble.className = 'bubble';
    bubble.textContent = text;
    wrap.appendChild(bubble);
    log.appendChild(wrap);
    scroll();
  }

  function specialistBubble(text) {
    const { wrap, bubble } = agentBubble(false);
    wrap.classList.add('specialist');
    const from = document.createElement('span');
    from.className = 'msg-from';
    from.textContent = 'Lumen specialist';
    wrap.prepend(from);
    bubble.textContent = text;
    scroll();
  }

  // While a specialist holds the chat, the header says who the customer is talking to.
  function setHeld(value) {
    held = value;
    agentAvatar.textContent = held ? 'L' : 'A';
    agentName.textContent = held ? 'Lumen specialist' : 'Ava';
    agentStatus.textContent = held ? 'You are talking to a person' : 'Lumen support, replies instantly';
  }

  // Look for replies that a specialist has sent from the desk.
  async function checkReplies() {
    if (busy || checking || document.hidden) return;
    checking = true;
    try {
      const response = await fetch('/api/messages?after=' + lastId);
      if (!response.ok) return;
      const data = await response.json();
      for (const message of data.messages) {
        specialistBubble(message.content);
        lastId = message.id;
      }
      if (data.messages.length) speak(data.messages.map((message) => message.content).join(' '));
      if (data.messages.length || data.specialist !== held) refreshTickets();
      setHeld(data.specialist);
    } catch (error) { /* try again next time */ } finally {
      checking = false;
    }
  }

  function chip(event) {
    const el = document.createElement('div');
    el.className = 'tool-chip' + (event.ok === false ? ' failed' : '');
    const dot = document.createElement('span');
    dot.className = 'tool-dot';
    const label = document.createElement('strong');
    label.textContent = event.label || event.name || 'Tool';
    el.append(dot, label);
    if (event.detail) el.append(document.createTextNode(' ' + event.detail));
    log.appendChild(el);
    scroll();
  }

  function feedback(wrap, messageId) {
    if (!messageId) return;
    const bar = document.createElement('div');
    bar.className = 'feedback';
    const up = document.createElement('button');
    up.type = 'button';
    up.textContent = 'Helpful';
    const down = document.createElement('button');
    down.type = 'button';
    down.textContent = 'Not helpful';
    up.addEventListener('click', () => rate(messageId, 1, bar));
    down.addEventListener('click', () => rate(messageId, -1, bar));
    bar.append(up, down);
    wrap.appendChild(bar);
  }

  async function rate(messageId, rating, bar) {
    try {
      await fetch('/api/feedback', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message_id: messageId, rating })
      });
    } catch (error) { /* feedback is best effort */ }
    bar.innerHTML = '';
    const thanks = document.createElement('span');
    thanks.className = 'thanks';
    thanks.textContent = 'Thanks, noted.';
    bar.appendChild(thanks);
  }

  function speak(text) {
    if (!voiceOut || !text || !window.speechSynthesis) return;
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.rate = 1.02;
    utterance.pitch = 1.0;
    window.speechSynthesis.speak(utterance);
  }

  async function send(message) {
    if (busy || !message.trim()) return;
    busy = true;
    sendBtn.disabled = true;
    input.value = '';
    input.style.height = 'auto';
    if (window.speechSynthesis) window.speechSynthesis.cancel();

    userBubble(message);
    current = agentBubble(true);
    turnText = '';
    let finished = false;

    const handle = (event) => {
      if (event.type === 'token') {
        if (!current) current = agentBubble(false);
        current.bubble.classList.remove('typing');
        current.text += event.text;
        turnText += event.text;
        current.bubble.textContent = current.text;
        scroll();
      } else if (event.type === 'tool') {
        if (current && !current.text) {
          current.wrap.remove();
          current = null;
        }
        chip(event);
      } else if (event.type === 'done') {
        finished = true;
        if (current) feedback(current.wrap, event.message_id);
        if (turnText.trim()) speak(turnText);
      } else if (event.type === 'error') {
        if (current && !current.text) {
          current.wrap.remove();
          current = null;
        }
        chip({ ok: false, label: 'Notice', detail: event.message });
        if (!finished) finished = true;
      }
    };

    try {
      const response = await fetch('/api/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message })
      });
      if (response.status === 401) { window.location.reload(); return; }
      if (!response.ok || !response.body) {
        throw new Error('Request failed with status ' + response.status);
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let boundary;
        while ((boundary = buffer.indexOf('\n\n')) >= 0) {
          const raw = buffer.slice(0, boundary);
          buffer = buffer.slice(boundary + 2);
          for (const line of raw.split('\n')) {
            if (!line.startsWith('data: ')) continue;
            try { handle(JSON.parse(line.slice(6))); } catch (error) { /* skip bad frame */ }
          }
        }
      }
    } catch (error) {
      if (current && !current.text) {
        current.wrap.remove();
        current = null;
      }
      chip({ ok: false, label: 'Connection lost', detail: 'Please try sending that again.' });
    } finally {
      if (current && !current.text) {
        current.wrap.remove();
        current = null;
      }
      if (!finished && turnText.trim()) speak(turnText);
      current = null;
      busy = false;
      sendBtn.disabled = false;
      input.focus();
      refreshTickets();
    }
  }

  async function refreshTickets() {
    if (!ticketList) return;
    try {
      const response = await fetch('/api/tickets');
      if (!response.ok) return;
      const data = await response.json();
      ticketList.innerHTML = '';
      for (const ticket of data.tickets) {
        const li = document.createElement('li');
        const id = document.createElement('span');
        id.className = 'ticket-id';
        id.textContent = ticket.id;
        const title = document.createElement('span');
        title.className = 'ticket-title';
        title.textContent = ticket.title;
        const badge = document.createElement('span');
        badge.className = 'badge badge-' + ticket.status;
        badge.textContent = ticket.status.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
        li.append(id, title, badge);
        ticketList.appendChild(li);
      }
      ticketCount.textContent = data.tickets.length;
      ticketEmpty.hidden = data.tickets.length > 0;
    } catch (error) { /* sidebar is non critical */ }
  }

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    send(input.value);
  });

  input.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      form.requestSubmit();
    }
  });

  input.addEventListener('input', () => {
    input.style.height = 'auto';
    input.style.height = Math.min(input.scrollHeight, 132) + 'px';
  });

  // ------------------------------------------------------------ voice

  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  let recognition = null;
  let listening = false;

  function setListening(value) {
    listening = value;
    mic.setAttribute('aria-pressed', value ? 'true' : 'false');
    mic.title = value ? 'Stop listening' : 'Speak instead of typing';
  }

  if (mic) {
    mic.addEventListener('click', () => {
      if (!Recognition) {
        chip({ ok: false, label: 'Voice input', detail: 'Use Chrome, Edge or a recent Safari for speech input.' });
        return;
      }
      if (listening) { recognition.stop(); return; }

      recognition = new Recognition();
      recognition.lang = 'en-US';
      recognition.interimResults = true;
      recognition.continuous = false;

      recognition.onstart = () => setListening(true);
      recognition.onerror = () => setListening(false);
      recognition.onend = () => {
        setListening(false);
        if (heard && input.value.trim()) form.requestSubmit();
      };
      let heard = false;
      recognition.onresult = (event) => {
        let transcript = '';
        for (let i = event.resultIndex; i < event.results.length; i += 1) {
          transcript += event.results[i][0].transcript;
        }
        heard = true;
        input.value = transcript;
        input.dispatchEvent(new Event('input'));
      };

      try { recognition.start(); } catch (error) { setListening(false); }
    });
  }

  if (voiceToggle) {
    const paint = () => voiceToggle.setAttribute('aria-pressed', voiceOut ? 'true' : 'false');
    paint();
    voiceToggle.addEventListener('click', () => {
      voiceOut = !voiceOut;
      localStorage.setItem('ava-voice', voiceOut ? 'on' : 'off');
      paint();
      if (!voiceOut && window.speechSynthesis) window.speechSynthesis.cancel();
    });
  }

  setInterval(checkReplies, 4000);
  document.addEventListener('visibilitychange', checkReplies);

  scroll();
  input.focus();
})();
