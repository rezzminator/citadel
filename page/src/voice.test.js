import { expect, mock, test } from 'bun:test';

mock.module('@pipecat-ai/client-js', () => ({
  PipecatClient: class {
    connect = async () => {
      throw Object.assign(new Error('Permission denied'), { name: 'NotAllowedError' });
    };
    disconnect = async () => {};
  },
}));
mock.module('@pipecat-ai/small-webrtc-transport', () => ({ SmallWebRTCTransport: class {} }));

test('a refused microphone is answered with the way back that this window has', async () => {
  globalThis.Audio = class {};
  const { Line } = await import('./voice.js');
  const said = [];
  const line = new Line({ origin: '', headers: () => ({}) }, { detach() {} }, null, (word, detail) => said.push([word, detail]));
  await line.start();
  expect(said.at(-1)).toEqual([
    'failed',
    'The browser refused the microphone. Open the ⋮ menu in this window’s title bar, go to this page’s site settings, allow Microphone, then reload the page. If Brave asks, choose to allow it on every visit, not “Allow this time”.',
  ]);
});
