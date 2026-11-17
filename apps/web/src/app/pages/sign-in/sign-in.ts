import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { SessionService } from '../../core/session.service';
import { Icon, Mark } from '../../shared/icon';

/** Shown when the API requires a session (auth.required in config/settings.yaml). */
@Component({
  selector: 'eai-sign-in',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FormsModule, Icon, Mark],
  template: `
    <div class="page">
      <section class="pitch">
        <div class="brand"><eai-mark [size]="40" /><span><b>Enterprise AI</b><small>Assistant</small></span></div>
        <h1>Know how your code, data and reports connect.</h1>
        <p>Cited answers across Java, SQL, ETL packages and Power BI, a dependency graph that shows what a change
          breaks, and verified numbers from read-only sample databases.</p>
        <ul>
          <li><eai-icon name="shield" [size]="18" /> Every claim cites the passage it rests on</li>
          <li><eai-icon name="map" [size]="18" /> Impact traced through code, views, ETL and reports</li>
          <li><eai-icon name="check" [size]="18" /> Changes filed only after a person approves them</li>
        </ul>
      </section>
      <form class="card" (ngSubmit)="submit()">
        <span class="eyebrow">Welcome back</span>
        <h2>Sign in</h2>
        <label class="field">Username
          <input name="username" autocomplete="username" [ngModel]="username()" (ngModelChange)="username.set($event)" autofocus />
        </label>
        <label class="field">Password
          <input name="password" type="password" autocomplete="current-password" [ngModel]="password()" (ngModelChange)="password.set($event)" />
        </label>
        @if (error()) { <p class="note error">{{ error() }}</p> }
        <button class="btn gold" type="submit" [disabled]="busy() || !username().trim() || !password()">
          @if (busy()) { <span class="spin"></span> Signing in… } @else { Sign in <eai-icon name="arrow" [size]="16" /> }
        </button>
        <p class="hint roles"><b>developer</b> asks and requests changes · <b>data</b> also sees rows from the sample
          databases · <b>approver</b> approves changes. Accounts are created with <code>eai users</code>.</p>
      </form>
    </div>
  `,
  styles: [`
    :host { display: block; min-height: 100vh; background:
      radial-gradient(90% 70% at 100% 0%, rgba(201, 162, 39, .18), transparent 60%),
      radial-gradient(70% 60% at 0% 100%, rgba(47, 102, 214, .25), transparent 60%),
      linear-gradient(160deg, var(--navy-900), var(--navy-950)); }
    .page { min-height: 100vh; display: grid; grid-template-columns: 1.1fr 420px; gap: 64px; align-items: center;
      max-width: 1120px; margin: 0 auto; padding: 40px 32px; }
    .pitch { color: #c9d5ec; }
    .brand { display: flex; align-items: center; gap: 12px; color: var(--white); margin-bottom: 42px; }
    .brand span { display: flex; flex-direction: column; line-height: 1.1; }
    .brand b { font-size: 18px; }
    .brand small { font-size: 11px; letter-spacing: .28em; text-transform: uppercase; color: var(--gold-400); margin-top: 3px; }
    h1 { color: var(--white); font-size: 40px; line-height: 1.12; font-weight: 720; letter-spacing: -.025em; max-width: 560px; }
    .pitch p { margin: 18px 0 26px; font-size: 16px; max-width: 540px; line-height: 1.6; }
    ul { list-style: none; padding: 0; margin: 0; display: flex; flex-direction: column; gap: 12px; }
    li { display: flex; align-items: center; gap: 12px; font-size: 14.5px; color: #e3eaf8; }
    li eai-icon { color: var(--gold-400); }
    form.card { display: flex; flex-direction: column; gap: 14px; padding: 30px 30px 26px; border-radius: 20px;
      box-shadow: var(--shadow-lg); border-top: 3px solid var(--gold-500); }
    form h2 { font-size: 24px; margin-top: -6px; margin-bottom: 4px; }
    .btn { height: 42px; margin-top: 4px; }
    .roles { font-size: 12px; line-height: 1.55; }
    @media (max-width: 860px) { .page { grid-template-columns: 1fr; gap: 28px; } h1 { font-size: 30px; } }
  `],
})
export class SignIn {
  private readonly session = inject(SessionService);
  private readonly router = inject(Router);
  protected readonly username = signal('');
  protected readonly password = signal('');
  protected readonly error = signal<string | null>(null);
  protected readonly busy = signal(false);

  protected async submit(): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    this.error.set(null);
    try {
      await this.session.signIn(this.username().trim().toLowerCase(), this.password());
      await this.router.navigate(['/']);
    } catch (err) {
      this.error.set((err as Error).message);
      this.password.set('');
    } finally {
      this.busy.set(false);
    }
  }
}
