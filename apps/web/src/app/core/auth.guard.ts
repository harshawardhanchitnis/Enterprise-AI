import { inject } from '@angular/core';
import { type CanActivateFn, Router } from '@angular/router';
import { SessionService } from './session.service';

// inject() works only before the first await: take what the guard needs first.

/** Pages need a session when the API requires logins; otherwise everyone may enter. */
export const signedIn: CanActivateFn = async () => {
  const session = inject(SessionService);
  const router = inject(Router);
  await session.start();
  return session.needsSignIn() ? router.createUrlTree(['/sign-in']) : true;
};

/** The sign-in page is only for when a session is required and missing. */
export const signedOut: CanActivateFn = async () => {
  const session = inject(SessionService);
  const router = inject(Router);
  await session.start();
  return session.needsSignIn() ? true : router.createUrlTree(['/']);
};
