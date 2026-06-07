# Data Processing Agreement (DPA) Template

This Data Processing Agreement ("DPA") amends and supplements the Master Services Agreement between the Customer ("Data Controller") and Orchestrator Platform ("Data Processor").

## 1. Scope of Processing
The Data Processor provides an AI routing and orchestration platform. Processing is limited to the automated evaluation, routing, and telemetry logging of API payloads to third-party Large Language Model providers.

## 2. PII Scrubbing & Zero Retention Guarantee
The Data Processor employs automated PII (Personally Identifiable Information) scrubbing mechanisms. 
- **Volatile Memory:** Payloads are processed in volatile memory (RAM) for routing purposes.
- **Telemetry Masking:** Prior to persistent storage in the Data Processor's telemetry warehouse, regex and ML-based scrubbing filters redact recognized PII and authentication tokens.
- **Model Training:** The Data Processor strictly prohibits the use of unmasked Customer payloads for training any underlying foundational models.

## 3. Sub-processors
The Data Controller authorizes the engagement of the following Sub-processors:
- **AWS / Azure / GCP:** Infrastructure hosting and managed databases.
- **OpenAI, LLC:** (If enabled by Customer config) LLM Inference.
- **Anthropic, PBC:** (If enabled by Customer config) LLM Inference.
- **Google LLC:** (If enabled by Customer config) LLM Inference.

*Note: The Customer maintains absolute control over which LLM Sub-processors receive data via the Routing Policy Editor.*

## 4. Security Measures
The Data Processor shall implement and maintain appropriate technical and organizational measures, including:
- Encryption of data in transit (TLS 1.3) and at rest (AES-256).
- Strict multi-tenant logical isolation.
- Continuous vulnerability monitoring and automated incident alerting.

## 5. Audit Rights
Upon 30 days written notice, the Data Controller may request an audit of the Data Processor's compliance with this DPA, satisfied primarily via the provision of the Data Processor's latest SOC 2 Type II report.
