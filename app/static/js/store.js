import { api } from './api.js';

export const state = {
  me: null,
  channels: [],
  currentId: null,
  autoSort: localStorage.getItem('autoSort') !== '0',
};

const bus = new EventTarget();

export const emit = (type, detail) => bus.dispatchEvent(new CustomEvent(type, { detail }));

export const on = (type, handler) => bus.addEventListener(type, (event) => handler(event.detail));

export const currentChannel = () => state.channels.find((c) => c.id === state.currentId) || null;

export async function loadChannels() {
  state.channels = await api('GET', '/api/channels');
  emit('channels');
}
