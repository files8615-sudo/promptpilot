import React, { useState } from 'react';
import { OrgSetupStep } from './steps/OrgSetupStep';
import { BudgetConfigStep } from './steps/BudgetConfigStep';
import { ProviderKeysStep } from './steps/ProviderKeysStep';
import { FirstRouteStep } from './steps/FirstRouteStep';

const STEPS = ['Organization', 'Budget Caps', 'Provider Keys', 'First Route'];

export const OnboardingWizard: React.FC = () => {
  const [currentStep, setCurrentStep] = useState(0);
  const [formData, setFormData] = useState<Record<string, any>>({});

  const update = (data: Record<string, any>) => setFormData(prev => ({ ...prev, ...data }));
  const next = () => setCurrentStep(s => Math.min(s + 1, STEPS.length - 1));
  const back = () => setCurrentStep(s => Math.max(s - 1, 0));

  const stepComponents = [
    <OrgSetupStep onNext={next} onUpdate={update} />,
    <BudgetConfigStep onNext={next} onBack={back} onUpdate={update} />,
    <ProviderKeysStep onNext={next} onBack={back} onUpdate={update} />,
    <FirstRouteStep formData={formData} onBack={back} />,
  ];

  return (
    <div className="min-h-screen bg-slate-950 flex items-center justify-center p-6 font-sans">
      <div className="w-full max-w-2xl">
        {/* Header */}
        <div className="text-center mb-10">
          <div className="inline-flex items-center gap-2 px-4 py-1.5 rounded-full bg-blue-500/10 border border-blue-500/30 mb-6">
            <div className="w-2 h-2 rounded-full bg-blue-400 animate-pulse" />
            <span className="text-blue-400 text-sm font-medium">Setup Wizard</span>
          </div>
          <h1 className="text-4xl font-bold text-white tracking-tight mb-3">
            Welcome to Orchestrator
          </h1>
          <p className="text-slate-400 text-lg">Let's get your enterprise workspace ready in 4 steps.</p>
        </div>

        {/* Step Indicator */}
        <div className="flex items-center justify-between mb-8 px-2">
          {STEPS.map((step, idx) => (
            <React.Fragment key={step}>
              <div className="flex flex-col items-center gap-1.5">
                <div className={`w-9 h-9 rounded-full flex items-center justify-center text-sm font-bold transition-all duration-300 ${
                  idx < currentStep ? 'bg-emerald-500 text-white' :
                  idx === currentStep ? 'bg-blue-500 text-white ring-4 ring-blue-500/20' :
                  'bg-slate-800 text-slate-500'
                }`}>
                  {idx < currentStep ? '✓' : idx + 1}
                </div>
                <span className={`text-xs font-medium ${idx === currentStep ? 'text-white' : 'text-slate-500'}`}>
                  {step}
                </span>
              </div>
              {idx < STEPS.length - 1 && (
                <div className={`flex-1 h-px mx-3 mt-[-14px] transition-all duration-500 ${idx < currentStep ? 'bg-emerald-500' : 'bg-slate-800'}`} />
              )}
            </React.Fragment>
          ))}
        </div>

        {/* Step Card */}
        <div className="bg-slate-900 border border-slate-700/60 rounded-2xl p-8 shadow-2xl shadow-black/40">
          {stepComponents[currentStep]}
        </div>
      </div>
    </div>
  );
};
