import time
import unittest
from unittest.mock import patch

import app as weather_app


class WeatherApiTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = weather_app.app.test_client()

    def test_health_endpoint(self):
        response = self.client.get('/api/health')
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload['code'], 200)
        self.assertIn('cityDictLoaded', payload)

    @patch.object(weather_app, '_record_search')
    @patch.object(weather_app, '_fetch_aqi')
    @patch.object(weather_app, '_qweather_get')
    @patch.object(weather_app, '_resolve_city_id')
    def test_weather_endpoint_with_mock_data(self, mock_resolve, mock_qweather, mock_aqi, mock_record):
        mock_resolve.return_value = ('101010100', '北京')
        mock_aqi.return_value = (48, '优')
        mock_qweather.side_effect = [
            {
                'code': '200',
                'now': {
                    'text': '晴',
                    'temp': '22',
                    'feelsLike': '21',
                    'humidity': '36',
                    'windDir': '东南风',
                    'windSpeed': '12',
                    'windScale': '3'
                }
            },
            {
                'code': '200',
                'hourly': [
                    {'fxTime': '2026-03-24T08:00+08:00', 'temp': '22', 'pop': '0'},
                    {'fxTime': '2026-03-24T09:00+08:00', 'temp': '24', 'pop': '5'}
                ]
            },
            {
                'code': '200',
                'daily': [
                    {'fxDate': '2026-03-24', 'tempMax': '26', 'tempMin': '17', 'textDay': '晴', 'pop': '0'},
                    {'fxDate': '2026-03-25', 'tempMax': '27', 'tempMin': '18', 'textDay': '多云', 'pop': '20'}
                ]
            }
        ]

        response = self.client.get('/api/weather?location=北京')
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()

        self.assertEqual(payload['code'], 200)
        self.assertEqual(payload['city'], '北京')
        self.assertEqual(payload['aqi'], 48)
        self.assertTrue(len(payload['hourly']['times']) >= 2)
        self.assertTrue(len(payload['scenes']) >= 4)
        mock_record.assert_called_once()

    def test_register_login_flow(self):
        stamp = str(int(time.time() * 1000))
        email = f'demo_{stamp}@example.com'
        password = 'pass1234'

        register_response = self.client.post(
            '/api/auth/register',
            json={'username': 'demo_user', 'email': email, 'password': password}
        )
        self.assertEqual(register_response.status_code, 200)
        self.assertEqual(register_response.get_json()['code'], 200)

        login_response = self.client.post(
            '/api/auth/login',
            json={'email': email, 'password': password}
        )
        self.assertEqual(login_response.status_code, 200)
        login_payload = login_response.get_json()
        self.assertEqual(login_payload['code'], 200)
        self.assertEqual(login_payload['user']['email'], email)


if __name__ == '__main__':
    unittest.main()
