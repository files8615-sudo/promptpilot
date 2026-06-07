import http from 'k6/http';
import { check, sleep } from 'k6';

export let options = {
    scenarios: {
        ramping_load: {
            executor: 'ramping-arrival-rate',
            startRate: 10,
            timeUnit: '1s',
            preAllocatedVUs: 100,
            maxVUs: 500,
            stages: [
                { target: 50, duration: '30s' },
                { target: 100, duration: '1m' },
                { target: 150, duration: '1m' },
                { target: 200, duration: '1m' }, // push beyond your limit
                { target: 0, duration: '30s' },
            ],
        },
    },
    thresholds: {
        http_req_duration: ['p(95)<2000'], // target latency
        http_req_failed: ['rate<0.02'],    // <2% failure
    },
};

export default function () {
    let res = http.post(
        'http://127.0.0.1:8000/analyze-prompt',
        JSON.stringify({ raw_prompt: "optimize this prompt" }),
        { headers: { 
            'Content-Type': 'application/json',
            'X-Loadtest-Bypass': '1'
        } }
    );

    check(res, {
        'status is 200 or 429': (r) => r.status === 200 || r.status === 429,
    });

    sleep(0.5);
}