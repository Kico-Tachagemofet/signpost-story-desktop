import { PlayController } from './play-controller.js';

export class JourneyController extends PlayController {
  constructor(client, host, options = {}) {
    const api = host?.play;
    super(client, { play: api && { view: input => api.journeyView(input), preview: input => api.journeyPreview(input),
      act: input => api.journeyAct(input), requestStatus: input => api.journeyStatus(input) } },
    { ...options, namespace: 'stormwreck-journey/1', makeId: options.makeId || (() => 'journey-' + crypto.randomUUID()) });
  }
  async choose(action, { routeId, seconds, declarationId } = {}) {
    this.sync(); const state = this.snapshot, connection = this.client.getSnapshot();
    if (!state.scope || state.pending || state.attempt || state.peerBlocked || state.worldBlocked || !connection.connected
      || connection.readOnly || connection.loading || connection.recovery || connection.openFailure || connection.endpoint?.status !== 'ready') return;
    let intent;
    if (action === 'journey.travel') {
      const route = state.view?.routes?.find(row => row.route_id === routeId && row.executable);
      if (!route) return;
      intent = { request_id: this.makeId(), action_id: action, route_id: routeId };
    } else if (action === 'journey.wait' && Number.isSafeInteger(seconds) && seconds >= 1 && seconds <= 86400) {
      intent = { request_id: this.makeId(), action_id: action, seconds };
    } else return;
    if (declarationId) {
      if (!state.view?.clock_declarations?.some(row => row.id === declarationId)) return;
      intent.clock_declaration_id = declarationId;
    }
    const ticket = { scope: structuredClone(state.scope), expected_revision: state.revision, intent };
    const generation = this.generation, sequence = ++this.sequence;
    this.publish({ pending: true, preview: null, error: null });
    try {
      const response = await this.api.preview(structuredClone(ticket));
      if (generation !== this.generation || sequence !== this.sequence) return;
      if (response?.ok !== true || response.scope?.game_id !== state.scope.game_id || response.scope?.branch_id !== state.scope.branch_id)
        throw new Error(response?.detail || '这次旅程预览尚未完整返回。');
      this.publish({ pending: false, preview: { ticket, response: response.preview } });
    } catch (error) { if (generation === this.generation && sequence === this.sequence) this.publish({ pending: false, error: error.message }); }
  }
}
