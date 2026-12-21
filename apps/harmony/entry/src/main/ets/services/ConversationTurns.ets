import { ChatMessage } from '../models/Types';
import { ApiClient } from './ApiClient';

export interface DraftTurn {
  characterId: string;
  draft: string;
  chatOnly: boolean;
  clientId: string;
  text: string;
  status: string;
  pendingMode: string;
}

interface TurnReceipt {
  status: string;
}

export interface TurnHistory {
  rows: ChatMessage[];
  clientId: string;
  status: string;
}

// One instance per signed-in account. Only inactive conversations are stored
// here. Never persist private drafts or request bodies to preferences.
export class ConversationTurns {
  private parked: Map<string, DraftTurn> = new Map<string, DraftTurn>();

  park(id: string, turn: DraftTurn): void {
    if (!id) { return; }
    if (turn.draft || turn.clientId) {
      this.parked.set(id, turn);
    } else {
      this.parked.delete(id);
    }
  }

  take(id: string): DraftTurn | undefined {
    const turn = this.parked.get(id);
    this.parked.delete(id);
    return turn;
  }

  removeMissingCharacters(ids: string[]): void {
    this.parked.forEach((turn: DraftTurn, id: string) => {
      if (!ids.includes(turn.characterId)) { this.parked.delete(id); }
    });
  }

  clearPending(): void {
    this.parked.forEach((turn: DraftTurn, id: string) => {
      if (!turn.draft) {
        this.parked.delete(id);
      } else {
        turn.clientId = '';
        turn.text = '';
        turn.status = '';
        turn.pendingMode = 'off';
      }
    });
  }

  async read(api: ApiClient, id: string, activeId: string, pendingId: string,
    current: () => boolean): Promise<TurnHistory> {
    const parked = this.parked.get(id);
    const clientId: string = id === activeId ? pendingId : parked ? parked.clientId : '';
    const path: string = '/v1/conversations/' + encodeURIComponent(id);
    const query: string = clientId ? '?check_client_id=' + encodeURIComponent(clientId) : '';
    let rows = await api.request<ChatMessage[]>(path + '/messages' + query);
    let status: string = 'unknown';
    if (clientId && current()) {
      if (rows.some((row: ChatMessage) => row.role === 'user' && row.reply_completed === true)) {
        status = 'completed';
      } else {
        // A missing marker in the latest page is inconclusive. A new server
        // can confirm even an old request. An older server may return 404.
        try {
          const receipt = await api.request<TurnReceipt>(path + '/receipts/' + encodeURIComponent(clientId));
          status = receipt.status || 'unknown';
          if (status === 'completed' && current()) {
            // The server may have committed between these two reads.
            rows = await api.request<ChatMessage[]>(path + '/messages');
          }
        } catch (_) {
          // Keep the original key when no receipt is available. A confirmed
          // completion still stands even if the second history read failed.
        }
      }
    }
    return { rows: rows, clientId: clientId, status: status };
  }
}
