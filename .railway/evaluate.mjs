// Pure local evaluation: no Railway API, credentials, or deployment operations.
import definition, { partial } from './railway.ts';
const first = definition();
const second = definition();
if (JSON.stringify(first) !== JSON.stringify(second)) throw new Error('Non-deterministic IaC definition');
process.stdout.write(JSON.stringify({ partial, project: first }) + '\n');
