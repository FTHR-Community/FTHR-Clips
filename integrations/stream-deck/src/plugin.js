import streamDeck, { action, SingletonAction } from '@elgato/streamdeck';
import { BridgeClient } from './bridge.js';
import { Controller } from './controller.js';
import { registerActions } from './register.js';

const controller = new Controller(new BridgeClient());
registerActions({ streamDeck, action, SingletonAction }, controller);
setInterval(() => { if (controller.keys.size) void controller.poll(); }, 1500).unref();
streamDeck.connect();
