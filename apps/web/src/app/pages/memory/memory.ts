import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import {
  type MemoryEntry, type MemoryKind, type MemoryView, type Profile,
  decideEntry, deleteConversation, fetchEntries, fetchMemory, forgetMe, proposeEntry, saveProfile,
} from '../../core/api';
import { SessionService } from '../../core/session.service';
import { Icon } from '../../shared/icon';

/** What the assistant remembers about the signed-in user, the team's glossary and lessons, and "forget me". */
@Component({
  selector: 'eai-memory',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FormsModule, Icon],
  templateUrl: './memory.html',
  styleUrl: './memory.scss',
})
export class Memory {
  protected readonly session = inject(SessionService);
  protected readonly view = signal<MemoryView | null>(null);
  protected readonly glossary = signal<MemoryEntry[]>([]);
  protected readonly lessons = signal<MemoryEntry[]>([]);
  protected readonly error = signal<string | null>(null);
  protected readonly notice = signal<string | null>(null);

  // the profile form
  protected readonly defaultSystem = signal('');
  protected readonly style = signal('');
  protected readonly notes = signal('');
  // the proposal forms
  protected readonly term = signal('');
  protected readonly meaning = signal('');
  protected readonly lesson = signal('');
  protected readonly typed = signal('');

  protected readonly me = computed(() => this.session.user()?.username ?? 'local');
  protected readonly isApprover = computed(() => !this.session.user() || this.session.user()!.roles.includes('approver'));
  protected readonly mayPropose = computed(() => !this.session.user() || this.session.user()!.roles.length > 0);
  protected readonly sections = computed(() => [
    { kind: 'glossary' as MemoryKind, title: 'Team glossary', entries: this.glossary() },
    { kind: 'lessons' as MemoryKind, title: 'Lessons', entries: this.lessons() },
  ]);

  constructor() {
    void this.load();
  }

  private async load(): Promise<void> {
    try {
      const [v, g, l] = await Promise.all([fetchMemory(), fetchEntries('glossary'), fetchEntries('lessons')]);
      this.view.set(v);
      this.glossary.set(g);
      this.lessons.set(l);
      this.defaultSystem.set(v.profile.default_system ?? '');
      this.style.set(v.profile.answer_style ?? '');
      this.notes.set((v.profile.notes ?? []).join('\n'));
      this.error.set(null);
    } catch (err) {
      this.error.set(String((err as Error).message ?? err));
    }
  }

  private async run(action: () => Promise<unknown>, done?: string): Promise<void> {
    this.notice.set(null);
    try {
      await action();
      if (done) this.notice.set(done);
      this.error.set(null);
      await this.load();
    } catch (err) {
      this.error.set(String((err as Error).message ?? err));
    }
  }

  protected saveProfile(): void {
    const profile: Profile = {
      default_system: this.defaultSystem() || null,
      answer_style: (this.style() || null) as Profile['answer_style'],
      notes: this.notes().split('\n').map((n) => n.trim()).filter(Boolean).slice(0, 10),
    };
    void this.run(() => saveProfile(profile), 'Profile saved.');
  }

  protected deleteConversation(id: string): void {
    void this.run(() => deleteConversation(id), 'Conversation deleted.');
  }

  protected decide(kind: MemoryKind, key: string, approve: boolean): void {
    void this.run(() => decideEntry(kind, key, approve), approve ? 'Approved.' : 'Rejected.');
  }

  protected propose(kind: MemoryKind): void {
    const body = kind === 'glossary' ? { term: this.term(), meaning: this.meaning() } : { text: this.lesson() };
    void this.run(() => proposeEntry(kind, body), 'Proposed: an approver will see it here.').then(() => {
      this.term.set('');
      this.meaning.set('');
      this.lesson.set('');
    });
  }

  protected forget(): void {
    this.typed.set('');
    void this.run(async () => {
      const r = await forgetMe();
      const n = r.removed;
      this.notice.set(`Forgotten: ${n['profile'] ? 'your profile, ' : ''}${n['conversations']} conversation(s), ${n['proposals']} proposal(s), `
        + `${n['agent_runs'] ?? 0} agent run(s); your name was taken off ${n['anonymised']} approved entr${n['anonymised'] === 1 ? 'y' : 'ies'}. `
        + `Kept: ${r.kept}.`);
    });
  }

  protected approved(entries: MemoryEntry[]): MemoryEntry[] {
    return entries.filter((e) => e.status === 'approved');
  }

  protected proposed(entries: MemoryEntry[]): MemoryEntry[] {
    return entries.filter((e) => e.status === 'proposed');
  }

  protected when(at: string): string {
    return at.replace('T', ' ').slice(0, 16);
  }
}
