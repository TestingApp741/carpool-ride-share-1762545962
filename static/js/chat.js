import { showLoading, hideLoading, showError, clearError, debounce } from './ui_helpers.js';
import { sanitizeInput } from './security.js';
import { getCurrentUser } from './auth.js';

const ChatModule = (() => {
  // DOM Elements
  const chatContainer = document.querySelector('.chat-container');
  const messagesList = chatContainer?.querySelector('.chat-messages');
  const messageForm = chatContainer?.querySelector('.chat-form');
  const messageInput = messageForm?.querySelector('textarea[name="message"]');
  const sendButton = messageForm?.querySelector('button[type="submit"]');
  const typingIndicator = chatContainer?.querySelector('.typing-indicator');

  // State
  let websocket = null;
  let isConnected = false;
  let isTyping = false;
  let typingTimeout = null;
  let currentUser = null;
  let currentChatId = null;
  let messageQueue = [];
  let isSending = false;

  // Constants
  const TYPING_INDICATOR_TIMEOUT = 3000; // ms
  const WS_RECONNECT_DELAY = 5000; // ms

  // Utility: Sanitize and escape message content to prevent XSS
  function sanitizeMessageContent(content) {
    return sanitizeInput(content.trim());
  }

  // Utility: Format timestamp to readable string
  function formatTimestamp(isoString) {
    try {
      const date = new Date(isoString);
      return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    } catch {
      return '';
    }
  }

  // Render a single chat message in the UI
  function renderMessage(message) {
    if (!messagesList) return;

    const isOwnMessage = message.sender_id === currentUser?.id;
    const messageItem = document.createElement('li');
    messageItem.classList.add('chat-message');
    messageItem.classList.toggle('own-message', isOwnMessage);

    const senderName = document.createElement('span');
    senderName.className = 'chat-message-sender';
    senderName.textContent = message.sender_name || 'Unknown';

    const messageContent = document.createElement('p');
    messageContent.className = 'chat-message-content';
    messageContent.textContent = message.content;

    const timestamp = document.createElement('time');
    timestamp.className = 'chat-message-timestamp';
    timestamp.setAttribute('datetime', message.timestamp);
    timestamp.textContent = formatTimestamp(message.timestamp);

    messageItem.appendChild(senderName);
    messageItem.appendChild(messageContent);
    messageItem.appendChild(timestamp);

    messagesList.appendChild(messageItem);
    messagesList.scrollTop = messagesList.scrollHeight;
  }

  // Render multiple messages (e.g., chat history)
  function renderMessages(messages) {
    if (!messagesList) return;
    messagesList.innerHTML = '';
    messages.forEach(renderMessage);
  }

  // Show typing indicator UI
  function showTypingIndicator(senderName) {
    if (!typingIndicator) return;
    typingIndicator.textContent = `${senderName} is typing...`;
    typingIndicator.style.visibility = 'visible';
  }

  // Hide typing indicator UI
  function hideTypingIndicator() {
    if (!typingIndicator) return;
    typingIndicator.style.visibility = 'hidden';
    typingIndicator.textContent = '';
  }

  // Handle incoming WebSocket messages
  function handleWebSocketMessage(event) {
    try {
      const data = JSON.parse(event.data);
      switch (data.type) {
        case 'chat_message':
          if (data.chat_id === currentChatId) {
            renderMessage(data.message);
          }
          break;
        case 'typing':
          if (data.chat_id === currentChatId && data.sender_id !== currentUser?.id) {
            showTypingIndicator(data.sender_name);
            if (typingTimeout) clearTimeout(typingTimeout);
            typingTimeout = setTimeout(hideTypingIndicator, TYPING_INDICATOR_TIMEOUT);
          }
          break;
        case 'error':
          showError(`Chat error: ${data.message || 'Unknown error'}`);
          break;
        default:
          console.warn('Unknown WebSocket message type:', data.type);
      }
    } catch (err) {
      console.error('Failed to parse WebSocket message:', err);
    }
  }

  // Initialize WebSocket connection for real-time chat
  function initWebSocket(chatId) {
    if (websocket) {
      websocket.close();
      websocket = null;
    }
    if (!chatId) return;

    const protocol = window.location.protocol === 'https:' ? 'wss' : 'ws';
    const wsUrl = `${protocol}://${window.location.host}/ws/chat/${chatId}`;

    websocket = new WebSocket(wsUrl);

    websocket.addEventListener('open', () => {
      isConnected = true;
      clearError();
      flushMessageQueue();
    });

    websocket.addEventListener('message', handleWebSocketMessage);

    websocket.addEventListener('close', () => {
      isConnected = false;
      hideTypingIndicator();
      // Attempt reconnect after delay
      setTimeout(() => {
        if (currentChatId) initWebSocket(currentChatId);
      }, WS_RECONNECT_DELAY);
    });

    websocket.addEventListener('error', (event) => {
      console.error('WebSocket error:', event);
      showError('Connection error. Trying to reconnect...');
    });
  }

  // Send a chat message via WebSocket or queue if not connected
  function sendMessage(content) {
    if (!content || !currentChatId || !currentUser) return;

    const sanitizedContent = sanitizeMessageContent(content);
    if (!sanitizedContent) return;

    const messagePayload = {
      type: 'chat_message',
      chat_id: currentChatId,
      sender_id: currentUser.id,
      content: sanitizedContent,
      timestamp: new Date().toISOString(),
    };

    if (isConnected && websocket && websocket.readyState === WebSocket.OPEN) {
      websocket.send(JSON.stringify(messagePayload));
    } else {
      // Queue message to send later
      messageQueue.push(messagePayload);
    }
  }

  // Flush queued messages when WebSocket reconnects
  function flushMessageQueue() {
    if (!isConnected || !websocket || websocket.readyState !== WebSocket.OPEN) return;
    while (messageQueue.length > 0) {
      const msg = messageQueue.shift();
      websocket.send(JSON.stringify(msg));
    }
  }

  // Notify backend that current user is typing
  const notifyTyping = debounce(() => {
    if (!isConnected || !websocket || websocket.readyState !== WebSocket.OPEN) return;
    if (!currentChatId || !currentUser) return;

    const typingPayload = {
      type: 'typing',
      chat_id: currentChatId,
      sender_id: currentUser.id,
      sender_name: currentUser.name || 'You',
    };
    websocket.send(JSON.stringify(typingPayload));
  }, 1000);

  // Handle message form submission
  async function handleFormSubmit(event) {
    event.preventDefault();
    if (!messageInput || !sendButton) return;

    const content = messageInput.value;
    const sanitizedContent = sanitizeMessageContent(content);
    if (!sanitizedContent) {
      showError('Cannot send empty message.');
      return;
    }

    sendButton.disabled = true;
    clearError();

    try {
      sendMessage(sanitizedContent);
      messageInput.value = '';
      messageInput.focus();
    } catch (err) {
      showError('Failed to send message. Please try again.');
      console.error('Send message error:', err);
    } finally {
      sendButton.disabled = false;
    }
  }

  // Handle input event on message textarea to notify typing
  function handleInput() {
    if (!messageInput) return;
    if (messageInput.value.trim().length > 0) {
      notifyTyping();
    }
  }

  // Fetch chat history from backend REST API
  async function fetchChatHistory(chatId) {
    if (!chatId) return;
    showLoading();
    try {
      const response = await fetch(`/api/chat/${chatId}/messages`, {
        credentials: 'include',
        headers: { 'Accept': 'application/json' },
      });
      if (!response.ok) {
        throw new Error(`Failed to fetch chat history: ${response.statusText}`);
      }
      const data = await response.json();
      if (Array.isArray(data.messages)) {
        renderMessages(data.messages);
      }
    } catch (err) {
      showError('Unable to load chat history.');
      console.error('Fetch chat history error:', err);
    } finally {
      hideLoading();
    }
  }

  // Initialize chat module with given chatId
  async function init(chatId) {
    if (!chatContainer || !messageForm || !messageInput || !sendButton) {
      console.warn('Chat UI elements missing, aborting chat initialization.');
      return;
    }

    currentUser = getCurrentUser();
    if (!currentUser) {
      showError('User not authenticated. Please log in to chat.');
      return;
    }

    currentChatId = chatId;
    clearError();
    hideTypingIndicator();

    // Fetch existing messages
    await fetchChatHistory(chatId);

    // Setup WebSocket connection
    initWebSocket(chatId);

    // Setup event listeners
    messageForm.addEventListener('submit', handleFormSubmit);
    messageInput.addEventListener('input', handleInput);
  }

  // Cleanup chat module (e.g., on page unload or chat switch)
  function cleanup() {
    if (websocket) {
      websocket.close();
      websocket = null;
    }
    if (messageForm) {
      messageForm.removeEventListener('submit', handleFormSubmit);
    }
    if (messageInput) {
      messageInput.removeEventListener('input', handleInput);
    }
    if (messagesList) {
      messagesList.innerHTML = '';
    }
    hideTypingIndicator();
    clearError();
    currentChatId = null;
    currentUser = null;
    messageQueue = [];
  }

  return {
    init,
    cleanup,
  };
})();

export default ChatModule;