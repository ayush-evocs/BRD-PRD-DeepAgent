# EHS ML Engine - Orchestration & Transformation Architecture Design

This document describes the orchestration architecture and data transformation pipelines for the entire EHS ML Engine, which coordinates **8 specialized machine learning models (M-01 to M-08)** deployed on Azure ML.

---

## 1. High-Level Orchestration Flow

The EHS ML Engine operates in two modes: **Batch Offline Training & Pipelines** and **Real-Time API Inference**.

```mermaid
graph TD
    %% Ingestion
    subgraph Ingestion [Data Ingestion & Shared Layer]
        D1[(ADLS Gen2 Gold Zone)] --> D_Load[adls_loader.py]
        D2[(Azure SQL Database)] --> D_Load
        D_Load --> FE[feature_engineering.py]
        FE --> SD[shared.schema Pydantic]
    end

    %% Batch Training
    subgraph Batch [Batch Training Pipelines - Azure ML v2]
        FE --> M01_T[M-01: Trend Forecaster]
        FE --> M02_T[M-02: Risk Classifier]
        FE --> M03_T[M-03: Feature Explainer]
        FE --> M04_T[M-04: Anomaly Detector]
        FE --> M06_T[M-06: Scenario Simulator]
    end

    %% Real-time Inference
    subgraph RealTime [Real-Time Inference Orchestration]
        Gateway[Gateway / Evocs Nexus VNet] --> PII[pii_stripping.py]
        PII --> M05_I[M-05: Text Analyser GPT-4o]
        PII --> M08_I[M-08: Action Recommender RAG]
        
        M01_I[M-01 Inference] --> M07_I[M-07: Resource Planner LP]
        M02_I[M-02 Inference] --> M07_I
    end

    M01_T -->|Register Model| MR[Model Registry]
    M02_T -->|Register Model| MR
    M03_T -->|Register Model| MR
    M04_T -->|Register Model| MR
    M06_T -->|Register Model| MR

    MR --> M01_I
    MR --> M02_I
    MR --> M07_I
```

---

## 2. Ingestion & Shared Feature Engineering Pipeline

All models ingest data using a unified, robust shared pipeline to ensure consistency and prevent training-serving skew:

1. **Ingestion Loader (`adls_loader.py`)**:
   - Primary source: ADLS Gen2 (Gold Zone tables: `fact_incident`, `dim_project`, `dim_project_date`, `fact_obs_sentiment`).
   - Fallback source: Azure SQL Database or local synthetic CSV files for development/CI.
2. **Feature Engineering (`feature_engineering.py`)**:
   - Calculates time-varying statistics (e.g. rolling 4-week incident rates, sentiment deltas, and compliance trends) and static facility parameters.
3. **Data Dictionary (`schema.py`)**:
   - Enforces data type and schema constraints using Pydantic models.

---

## 3. The 8 Models & Their Coordination Roles

The platform contains 8 models, each playing a specific role in trend forecasting, anomaly detection, risk assessment, or decision optimization:

| Model ID | Model Name | Primary Algorithm | Orchestration Role / Dependencies |
| :--- | :--- | :--- | :--- |
| **M-01** | **Trend Forecaster** | LSTM (PyTorch) | Predicts incident probability, lost days, and incident count over 30/60/90-day horizons. **Feeds M-07**. |
| **M-02** | **Risk Classifier** | XGBoost + Platt | Classifies immediate campus risk levels. **Feeds M-07**. |
| **M-03** | **Feature Explainer** | Random Forest + SHAP | Explains features driving risk predictions from M-02. |
| **M-04** | **Anomaly Detector** | Isolation Forest | Identifies unusual telemetry or incident reports (3-tier). |
| **M-05** | **Text Analyser** | GPT-4o Prompting | Performs PII-stripped semantic analysis of raw EHS incident descriptions. |
| **M-06** | **Scenario Simulator** | Monte Carlo + Copula | Simulates multi-campus risk outcomes under hypothetical environmental scenarios. |
| **M-07** | **Resource Planner** | Linear Programming | Optimizes safety resource allocation across campuses. **Depends on inputs from M-01 and M-02**. |
| **M-08** | **Action Recommender** | RAG + MCDA | Recommends mitigations based on standard operating procedures. |

---

## 4. Pipeline Execution Flows

### A. Batch Training Orchestration (Azure ML)
1. **Trigger**: Triggered via Azure DevOps pipelines (`azure-pipelines.yml`) or scheduled Azure ML Jobs.
2. **Data Fetch**: Runs `adls_loader.py` to pull gold tables.
3. **Model Step Runs**: Runs training scripts (`training/train.py`) in parallel on AML compute instances.
4. **Tracking**: Each run logs metadata, parameters, and loss metrics to MLflow (`shared.aml_client`).
5. **Registration**: Validated models are saved in the Azure ML registry (`shared.model_registry`) and tagged with their training commit SHA.

### B. Real-Time Inference Orchestration (Evocs Nexus integration)
1. **Gateway Request**: The backend API sends campus IDs and current logs.
2. **PII Masking**: The request passes through `pii_stripping.py` (which uses Microsoft Presidio + regex filters) to remove names, IPs, and locations before forwarding to LLMs.
3. **Parallel Scoring**:
   - **M-01** runs LSTM scoring to obtain forecast trends.
   - **M-02** runs XGBoost scoring to get classification scores.
4. **Decision & Resource Allocation**:
   - Outputs of M-01 and M-02 are passed directly to **M-07 (LP Optimizer)** to optimize inspector routes and PPE distributions.
   - Outputs are also sent to **M-03 (SHAP)** to generate explanations and **M-08 (RAG)** to suggest mitigation steps.
5. **Response Assembler**: Gathers predictions, explanations, recommendations, and optimized resources, returning a unified schema to the frontend.

---

## 5. Governance and Hard Execution Rules

To guarantee platform compliance and security, the pipelines enforce the following execution rules:

* **PII Masking Mandatory**: Under no circumstances should raw textual descriptions be forwarded to LLMs (M-05, M-08) without passing through `pii_stripping.strip_pii`.
* **Private Network Ingress**: All online endpoints must sit inside the private Evocs Nexus VNet. Public traffic is blocked.
* **M-07 Constraint**: The Resource Planner must remain a deterministic Linear Programming optimizer (`scipy.optimize.linprog`) to maintain predictability and speed. Reinforcement learning is strictly prohibited.
* **Geographical Isolation**: No training jobs, databases, or API serving endpoints may run on India-based cloud resources due to client data sovereignty restrictions.
