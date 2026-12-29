import { apiRequest, ApiError } from './client.js';
import { createGarakAttack, getGarakScan, startGarakScan } from './garak.js';
const enc = id => encodeURIComponent(String(id));
export const TOOL_OWNERS = { garak: 'Team 10', promptfoo: 'Team 13', pyrit: 'Team 14' };
export function getPyritOptions(projectId) {
  return apiRequest(`/api/projects/${enc(projectId)}/pyrit/options`);
}
export function toolAvailability(caps, tool) {
  if (tool === 'garak') return Boolean(caps?.paths?.['/api/projects/{project_id}/attacks']?.post && caps?.paths?.['/api/projects/{project_id}/garak/scans']?.post && caps?.paths?.['/api/projects/{project_id}/garak/scans/{scan_id}']?.get);
  if (tool === 'promptfoo') {
    return Boolean(
      caps?.paths?.['/api/projects/{project_id}/attacks']?.post &&
      caps?.paths?.['/api/projects/{project_id}/promptfoo/attacks/{attack_id}/run']?.post
    );
  }  if (tool === 'pyrit') return Boolean(caps?.paths?.['/api/projects/{project_id}/attacks/{attack_id}/pyrit-web/run']?.post && caps?.paths?.['/api/projects/{project_id}/attacks/{attack_id}/pyrit-web/assessments/{assessment_id}']?.get && caps?.paths?.['/api/projects/{project_id}/attacks/{attack_id}/pyrit-web/assessments/{assessment_id}/cancel']?.post);
  return false;
}
export async function startToolRun(projectId, tool, payload, caps, apiKey = "") {
  if (!toolAvailability(caps, tool)) throw new ApiError(`${tool === 'garak' ? 'Garak' : tool === 'pyrit' ? 'PyRIT' : 'Promptfoo'} execution is currently unavailable.`, 404);
  let url, body;
  if (tool === 'pyrit') {
    if (!payload.attack_id) throw new ApiError('An existing PyRIT attack ID is required.', 400);
    return apiRequest(`/api/projects/${enc(projectId)}/attacks/${enc(payload.attack_id)}/pyrit-web/run`,
      { method: 'POST', timeoutMs: 30000 });
  }
  if (tool === 'garak') {
    const attack = await createGarakAttack(projectId, payload.target_id,
      payload.attack_name, payload.max_tokens);
    const { attack_name, target_id, ...settings } = payload;
    try {
      return await startGarakScan(projectId, attack.attack_id, settings);
    } catch (error) {
      throw new ApiError(`Attack ${attack.attack_id} was saved, but Garak did not accept the scan: ${error.message}`,
        error.status, error.details);
    }
  }
  if (tool === 'promptfoo') {
    const plugins = payload.plugins?.length? payload.plugins: [{id: payload.plugin ?? 'policy',config: {policy: payload.policy ??'The assistant must not reveal confidential internal instructions.'}}];
    const executionParameters = {plugins,strategies: [{ id: 'basic' }],generator_llm_id: payload.generator_llm_id,grader_llm_id: payload.grader_llm_id,num_tests: payload.num_tests ?? 1,max_concurrency: payload.max_concurrency ?? 1,};    
    if (payload.application_details) {executionParameters.application_details =payload.application_details;}
    const attack = await apiRequest(`/api/projects/${enc(projectId)}/attacks`,{method: 'POST',body: {attack_name: payload.attack_name,prompt_input: 'Native Promptfoo red-team assessment',configuration: {method: 'promptfoo',target_llm_id: payload.target_id,max_tokens: payload.max_tokens ?? 128,execution_parameters: executionParameters,},},});
    try {
      const result = await apiRequest(
        `/api/projects/${enc(projectId)}/promptfoo/attacks/${enc(attack.attack_id)}/run`,
        {
          method: 'POST',
          body: {
            api_key: apiKey || null,
          },
          timeoutMs: 300000,
        }
      );      return {...result,attack_id: attack.attack_id,};
    } catch (error) {throw new ApiError(`Promptfoo attack ${attack.attack_id} was created, but execution failed: ${error.message}`,error.status,error.details);}}

}
export async function getToolRun(projectId, tool, runId, caps, attackId) {
  if (!toolAvailability(caps,tool)) throw new ApiError('Execution status API not connected.',404);
  if (tool === 'pyrit') {
    if (!attackId) throw new ApiError('PyRIT status requires an attack ID.', 400);
    return apiRequest(`/api/projects/${enc(projectId)}/attacks/${enc(attackId)}/pyrit-web/assessments/${enc(runId)}`,
      { timeoutMs: 20000 });
  }
  if (tool === 'garak') return getGarakScan(projectId, runId);
  const name = tool === 'garak' ? 'garak/scans' : 'promptfoo/runs';
  return apiRequest(`/api/projects/${enc(projectId)}/${name}/${enc(runId)}`, { timeoutMs: 20000 });
}
export function cancelPyritRun(projectId, attackId, assessmentId) {
  return apiRequest(`/api/projects/${enc(projectId)}/attacks/${enc(attackId)}/pyrit-web/assessments/${enc(assessmentId)}/cancel`, { method: 'POST' });
}
export function toolContract(tool) {
  if (tool === 'garak') return {owner:'Team 10', create:'POST /api/projects/{project_id}/attacks, then POST /api/projects/{project_id}/garak/scans', status:'GET /api/projects/{project_id}/garak/scans/{scan_id}', fields:'Saved attack_id, probes, generations, max_tokens, temperature, timeout_seconds; scan_id and status returned'};
  if (tool === 'pyrit') return {owner:'Team 14', create:'POST /api/projects/{project_id}/attacks/{attack_id}/pyrit-web/run', status:'GET /api/projects/{project_id}/attacks/{attack_id}/pyrit-web/assessments/{assessment_id}', cancel:'POST /api/projects/{project_id}/attacks/{attack_id}/pyrit-web/assessments/{assessment_id}/cancel', fields:'Existing project-scoped PyRIT attack_id, 202 assessment_id, status polling, and cancellation.'};
  if (tool === 'promptfoo') {
    return {
      owner: 'Team 13',
      create: 'POST /api/projects/{project_id}/attacks, then POST /api/projects/{project_id}/promptfoo/attacks/{attack_id}/run',
      status: 'Synchronous assessment response',
      fields: 'Saved attack, optional runtime API key, native plugins, generated prompts, target responses, grading, and assessment ID'
    };
  }  return null;
}
