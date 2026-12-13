import { z } from 'zod';

export const emailSchema = z.string().trim().email('Enter a valid email address.');
export const forgotSchema = z.object({ email: emailSchema });
export const loginSchema = z.object({ email: emailSchema, password: z.string().min(1, 'Enter your password.') });
export const passwordSchema = z.string().min(12, 'Use at least 12 characters.').max(128, 'Password is too long.');
export const inviteSchema = z.object({ email: emailSchema, role: z.enum(['hospital_admin', 'doctor', 'hospital_staff']) });
export const setPasswordSchema = z.object({ password: passwordSchema, confirm: z.string() }).refine((value) => value.password === value.confirm, { path: ['confirm'], message: 'Passwords do not match.' });
