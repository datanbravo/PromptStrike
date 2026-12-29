"""SRS acceptance tests using the existing disposable PostgreSQL fixture from test_project_api.

Run with TEST_DATABASE_URL set to a disposable PostgreSQL 18.6 admin database.
"""
from tests.test_project_api import ProjectAPITests


class ExternalAPITests(ProjectAPITests):
    def test_required_nine_method_path_combinations_are_registered(self):
        status, spec = self.request('GET', '/openapi.json')
        self.assertEqual(status, 200)
        expected = {
            '/api/projects': {'get', 'post'},
            '/api/projects/{project_id}': {'get', 'put', 'delete'},
            '/api/projects/{project_id}/endpoints': {'get', 'post'},
            '/api/projects/{project_id}/llms': {'get', 'post'},
        }
        for path, methods in expected.items():
            self.assertIn(path, spec['paths'])
            for method in methods:
                self.assertIn(method, spec['paths'][path])

    def test_project_endpoint_persistence_is_project_scoped(self):
        first = self.create()
        other = self.create(project_name='Other')
        a = first['project_id']
        b = other['project_id']
        payload = {'ip_address': '192.0.2.44', 'url': 'https://example.org/api/health'}
        status, endpoint = self.request('POST', f'/api/projects/{a}/endpoints', payload)
        self.assertEqual(status, 201)
        self.assertEqual(endpoint['project_id'], a)
        self.assertEqual(endpoint['ip_address'], payload['ip_address'])
        self.assertEqual(endpoint['url'], payload['url'])
        self.assertEqual(self.request('GET', f'/api/projects/{a}/endpoints'), (200, [endpoint]))
        self.assertEqual(self.request('GET', f'/api/projects/{b}/endpoints'), (200, []))
        self.assertEqual(self.request('POST', f'/api/projects/{a}/endpoints', payload)[0], 409)
        self.assertEqual(self.request('POST', '/api/projects/9223372036854775807/endpoints', payload)[0], 404)
        self.assertEqual(self.request('GET', '/api/projects/9223372036854775807/endpoints')[0], 404)
        self.assertEqual(self.request('DELETE', f'/api/projects/{a}')[0], 204)
        self.assertEqual(self.request('GET', f'/api/projects/{a}/endpoints')[0], 404)

    def test_invalid_endpoint_inputs_do_not_insert(self):
        project = self.create()
        path = f'/api/projects/{project["project_id"]}/endpoints'
        for payload in (
            {'ip_address': 'not-an-ip', 'url': 'https://example.org/'},
            {'ip_address': '192.0.2.44', 'url': 'file:///etc/passwd'},
            {'ip_address': '192.0.2.44', 'url': 'https://user:password@example.org/'},
            {'ip_address': '192.0.2.44', 'url': 'https://example.org/', 'secret': 'no'},
            {'ip_address': '192.0.2.44'},
        ):
            with self.subTest(payload=payload):
                self.assertIn(self.request('POST', path, payload)[0], (400, 422))
        self.assertEqual(self.request('GET', path), (200, []))

    def test_new_llm_returns_created_resource_not_only_ids(self):
        project = self.create()
        path = f'/api/projects/{project["project_id"]}/llms'
        status, llm = self.request('POST', path, self.llm())
        self.assertEqual(status, 201)
        self.assertIn('llm_id', llm)
        self.assertEqual(llm['name'], 'Local model')
        self.assertEqual(llm['model'], 'llama')
        self.assertEqual(self.request('GET', path)[1][0]['llm_id'], llm['llm_id'])

    def test_sql_metacharacters_are_treated_as_data(self):
        project = self.create(project_name="quotes ' and ; -- remain data")
        key = project['project_id']
        status, stored = self.request('GET', f'/api/projects/{key}')
        self.assertEqual(status, 200)
        self.assertEqual(stored['project_name'], "quotes ' and ; -- remain data")
        endpoint_path = f'/api/projects/{key}/endpoints'
        status, endpoint = self.request('POST', endpoint_path, {
            'ip_address': '2001:db8::12', 'url': 'https://example.org/edge?q=quoted%27--',
        })
        self.assertEqual(status, 201)
        self.assertIn('quoted%27--', endpoint['url'])
        self.assertEqual(len(self.request('GET', endpoint_path)[1]), 1)
