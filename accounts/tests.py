from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

User = get_user_model()


class AuthTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_register_user(self):
        response = self.client.post('/api/auth/register/', {
            'username': 'alice',
            'password': 'testpass123',
            'role': 'USER',
        })
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['role'], 'USER')
        self.assertTrue(User.objects.filter(username='alice').exists())

    def test_register_provider(self):
        response = self.client.post('/api/auth/register/', {
            'username': 'dr_smith',
            'password': 'testpass123',
            'role': 'PROVIDER',
        })
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['role'], 'PROVIDER')

    def test_register_duplicate_username_fails(self):
        User.objects.create_user(username='alice', password='testpass123')
        response = self.client.post('/api/auth/register/', {
            'username': 'alice',
            'password': 'testpass123',
        })
        self.assertEqual(response.status_code, 400)

    def test_login_returns_tokens(self):
        User.objects.create_user(username='alice', password='testpass123')
        response = self.client.post('/api/auth/login/', {
            'username': 'alice',
            'password': 'testpass123',
        })
        self.assertEqual(response.status_code, 200)
        self.assertIn('access', response.data)
        self.assertIn('refresh', response.data)

    def test_register_invalid_role_rejected(self):
        response = self.client.post('/api/auth/register/', {
            'username': 'mallory',
            'password': 'testpass123',
            'role': 'ADMIN',
        })
        self.assertEqual(response.status_code, 400)

    def test_register_short_password_rejected(self):
        response = self.client.post('/api/auth/register/', {
            'username': 'alice',
            'password': 'short',
        })
        self.assertEqual(response.status_code, 400)

    def test_register_missing_fields_rejected(self):
        response = self.client.post('/api/auth/register/', {'username': 'alice'})
        self.assertEqual(response.status_code, 400)

    def test_me_requires_auth(self):
        self.assertEqual(self.client.get('/api/auth/me/').status_code, 401)
