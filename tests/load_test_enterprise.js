import http from 'k6/http';
import { check, sleep } from 'k6';

export const options = {
    vus: 50, // 50 concurrent administrators
    duration: '30s', // stress for 30 seconds
    thresholds: {
        http_req_duration: ['p(95)<500'], // 95% of requests must be under 500ms
        http_req_failed: ['rate<0.01'], // less than 1% failure rate
    },
};

const BASE_URL = 'http://localhost:8000/api';
const AUTH_TOKEN = 'super-secret-load-test-token';

export default function () {
    const params = {
        headers: {
            'Authorization': `Bearer ${AUTH_TOKEN}`,
        },
    };

    // 1. Stress the CSV Export (Heavy I/O + String Generation)
    let csvRes = http.get(`${BASE_URL}/governance/audit-logs?format=csv`, params);
    check(csvRes, {
        'csv export status is 200': (r) => r.status === 200,
        'csv is not empty': (r) => r.body.length > 1000,
    });

    // 2. Stress the JSON Viewer (API Performance)
    let jsonRes = http.get(`${BASE_URL}/governance/audit-logs?format=json`, params);
    check(jsonRes, {
        'json list status is 200': (r) => r.status === 200,
    });

    sleep(0.5); // wait 500ms between attempts
}
