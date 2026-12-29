import {test} from 'node:test';
import assert from 'node:assert/strict';
import {csvEndpoint} from '../src/lib/api/connectionCsv.js';
const endpoint='/api/projects/{project_id}/llms/import-csv';
function spec(path){ return {paths:{[path]:{post:{requestBody:{content:{'text/csv':{}}}}}}}; }
test('CSV importer requires a project-scoped LLM import route',()=>{
 assert.equal(csvEndpoint(spec(endpoint)),endpoint);
 assert.equal(csvEndpoint({paths:{[endpoint]:{get:{}}}}),null);
 assert.equal(csvEndpoint(spec('/api/llms/import-csv')),null);
});
