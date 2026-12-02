#!/usr/bin/env node
/**
 * bls_batch.mjs — BLS Spain liveness validator.
 *
 * Runs N sequential attempts against the appointment.blsspainbelarus.by
 * liveness endpoint. Differs from try_now_batch.mjs in three ways:
 *   1. Each attempt uses its own account from accounts.yaml (not clip rotation
 *      on a single anonymous page).
 *   2. Each attempt uses its own residential proxy.
 *   3. Login + navigation is semi-manual — the orchestrator opens the URL,
 *      operator logs in in the first run and the user-data-dir carries the
 *      session cookie for subsequent runs.
 *
 * Verdicts come from BLS's /Global/appointment/LivenessResponse endpoint.
 *
 * Usage:
 *   node tests/bls_batch.mjs --accounts accounts.yaml
 *
 * accounts.yaml layout: see orchestrator.py docstring.
 */

import { spawn } from 'node:child_process';
import { mkdir, writeFile, readFile } from 'node:fs/promises';
import { existsSync, readdirSync } from 'node:fs';
import { createServer }