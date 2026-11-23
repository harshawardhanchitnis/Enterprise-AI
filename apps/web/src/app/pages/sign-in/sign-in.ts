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
        @if (session.allowSignup()) {
          <div class="tabs" role="tablist">
            <button type="button" role="tab" [class.on]="mode() === 'in'" [attr.aria-selected]="mode() === 'in'" (click)="switchTo('in')">Sign in</button>
            <button type="button" role="tab" [class.on]="mode() === 'up'" [attr.aria-selected]="mode() === 'up'" (click)="switchTo('up')">Create account</button>
          </div>
        }
        <h2>{{ mode() === 'in' ? 'Welcome back' : 'Create your account' }}</h2>
        <p class="lead">{{ mode() === 'in' ? 'Sign in to continue to your workspace.' : 'It takes a few seconds. You can sign in straight away.' }}</p>
        @if (mode() === 'up') {
          <label class="field">Your name
            <input name="displayName" autocomplete="name" placeholder="e.g. Asha Kulkarni" [ngModel]="displayName()" (ngModelChange)="displayName.set($event)" />
          </label>
        }
        <label class="field">Username
          <input name="username" autocomplete="username" [placeholder]="mode() === 'up' ? 'lower-case letters and digits, e.g. asha' : ''"
                 [ngModel]="username()" (ngModelChange)="username.set($event)" autofocus />
        </label>
        <label class="field">Password
          <input name="password" type="password" [attr.autocomplete]="mode() === 'up' ? 'new-password' : 'current-password'"
                 [placeholder]="mode() === 'up' ? 'at least 10 characters' : ''" [ngModel]="password()" (ngModelChange)="password.set($event)" />
        </label>
        @if (mode() === 'up') {
          <label class="field">Confirm password
            <input name="confirm" type="password" autocomplete="new-password" [ngModel]="confirm()" (ngModelChange)="confirm.set($event)" />
          </label>
        }
        @if (mode() === 'up' && session.signupRoles().length) {
          <p class="roles">New accounts get the {{ session.signupRoles().join(' and ') }} roles.
            @if (!session.signupRoles().includes('approver')) { An administrator gives the approver role. }</p>
        }
        @if (error()) { <p class="note error">{{ error() }}</p> }
        <button class="btn gold" type="submit" [disabled]="busy() || !canSubmit()">
          @if (busy()) { <span class="spin"></span> {{ mode() === 'in' ? 'Signing in…' : 'Creating account…' }} }
          @else { {{ mode() === 'in' ? 'Sign in' : 'Create account' }} <eai-icon name="arrow" [size]="16" /> }
        </button>
        @if (session.allowSignup()) {
          <p class="switch">
            @if (mode() === 'in') { New here? <button type="button" class="link" (click)="switchTo('up')">Create an account</button> }
            @else { Already have an account? <button type="button" class="link" (click)="switchTo('in')">Sign in</button> }
          </p>
        }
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
    .tabs { display: grid; grid-template-columns: 1fr 1fr; gap: 4px; padding: 4px; border-radius: 12px;
      background: #eef1f7; margin-bottom: 6px; }
    .tabs button { height: 34px; border: 0; border-radius: 9px; background: transparent; font: inherit; font-size: 13.5px;
      font-weight: 600; color: var(--muted); cursor: pointer; }
    .tabs button.on { background: var(--white); color: var(--navy-900); box-shadow: 0 1px 3px rgba(10, 31, 71, .12); }
    .lead { margin: -8px 0 4px; font-size: 13.5px; color: var(--muted); }
    .roles { margin: 0; font-size: 12.5px; color: var(--muted); }
    .switch { margin: 2px 0 0; text-align: center; font-size: 13px; color: var(--muted); }
    .link { border: 0; background: none; padding: 0; font: inherit; font-weight: 600; color: var(--navy-700);
      cursor: pointer; text-decoration: underline; text-underline-offset: 2px; }
    @media (max-width: 860px) { .page { grid-template-columns: 1fr; gap: 28px; } h1 { font-size: 30px; } }
  `],
})
export class SignIn {
  protected readonly session = inject(SessionService);
  private readonly router = inject(Router);
  protected readonly username = signal('');
  protected readonly password = signal('');
  protected readonly error = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly mode = signal<'in' | 'up'>('in');
  protected readonly displayName = signal('');
  protected readonly confirm = signal('');

  protected canSubmit(): boolean {
    if (!this.username().trim() || !this.password()) return false;
    return this.mode() === 'in' || !!this.confirm();
  }

  protected switchTo(mode: 'in' | 'up'): void {
    this.mode.set(mode);
    this.error.set(null);
    this.password.set('');
    this.confirm.set('');
  }

  protected async submit(): Promise<void> {
    if (this.busy() || !this.canSubmit()) return;
    const username = this.username().trim().toLowerCase();
    if (this.mode() === 'up') {
      if (this.password().length < 10) return this.error.set('Use a password of at least 10 characters.');
      if (this.password() !== this.confirm()) return this.error.set('The two passwords do not match.');
    }
    this.busy.set(true);
    this.error.set(null);
    try {
      if (this.mode() === 'up') await this.session.signUp(username, this.password(), this.displayName().trim());
      else await this.session.signIn(username, this.password());
      await this.router.navigate(['/']);
    } catch (err) {
      this.error.set((err as Error).message);
      this.password.set('');
      this.confirm.set('');
    } finally {
      this.busy.set(false);
    }
  }
}
