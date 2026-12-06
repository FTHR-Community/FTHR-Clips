import { labels } from './controller.js';
export function registerActions({ streamDeck, action, SingletonAction }, controller) {
  for (const command of Object.keys(labels)) {
    class FthrAction extends SingletonAction {
      onWillAppear(ev) { return controller.appear(ev.action, command); }
      onWillDisappear(ev) { controller.disappear(ev.action); }
      onKeyDown(ev) { return controller.press(ev.action, command); }
    }
    const RegisteredAction = action({ UUID: `com.fthr.clips.${command.replaceAll('_', '-')}` })(FthrAction);
    streamDeck.actions.registerAction(new RegisteredAction());
  }
}
