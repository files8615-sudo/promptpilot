import { TrendingUp, Clock, Target, BarChart3 } from 'lucide-react'

function OptimizationPanel({ optimizationData }) {
  if (!optimizationData || !optimizationData.optimization_history) {
    return null
  }

  const { total_iterations, improvement, optimization_history } = optimizationData

  const getIterationColor = (score) => {
    if (score >= 9) return 'text-green-600 bg-green-100'
    if (score >= 7) return 'text-yellow-600 bg-yellow-100'
    return 'text-red-600 bg-red-100'
  }

  return (
    <div className="card">
      <h3 className="text-xl font-bold mb-4 flex items-center">
        <TrendingUp className="w-5 h-5 mr-2 text-purple-600" />
        Optimization Results
      </h3>

      {/* Summary Stats */}
      <div className="grid grid-cols-3 gap-4 mb-6">
        <div className="text-center p-4 bg-blue-50 rounded-lg">
          <Clock className="w-6 h-6 mx-auto mb-2 text-blue-600" />
          <div className="text-2xl font-bold text-blue-800">{total_iterations}</div>
          <div className="text-sm text-blue-600">Iterations</div>
        </div>

        <div className="text-center p-4 bg-green-50 rounded-lg">
          <Target className="w-6 h-6 mx-auto mb-2 text-green-600" />
          <div className="text-2xl font-bold text-green-800">
            {optimization_history[optimization_history.length - 1]?.score || 0}/10
          </div>
          <div className="text-sm text-green-600">Final Score</div>
        </div>

        <div className="text-center p-4 bg-purple-50 rounded-lg">
          <BarChart3 className="w-6 h-6 mx-auto mb-2 text-purple-600" />
          <div className="text-2xl font-bold text-purple-800">+{improvement}</div>
          <div className="text-sm text-purple-600">Improvement</div>
        </div>
      </div>

      {/* Optimization Timeline */}
      <div className="space-y-4">
        <h4 className="font-semibold text-gray-900 mb-3">Optimization Timeline</h4>

        <div className="space-y-3">
          {optimization_history.map((iteration, index) => (
            <div key={index} className="flex items-center space-x-4">
              {/* Timeline line */}
              <div className="flex flex-col items-center">
                <div className={`w-8 h-8 rounded-full flex items-center justify-center text-sm font-bold ${getIterationColor(iteration.score)}`}>
                  {index + 1}
                </div>
                {index < optimization_history.length - 1 && (
                  <div className="w-0.5 h-8 bg-gray-300 mt-2"></div>
                )}
              </div>

              {/* Iteration details */}
              <div className="flex-1 bg-gray-50 rounded-lg p-4">
                <div className="flex items-center justify-between mb-2">
                  <h5 className="font-medium text-gray-900">
                    Iteration {iteration.iteration}
                  </h5>
                  <span className={`px-2 py-1 rounded-full text-sm font-medium ${getIterationColor(iteration.score)}`}>
                    Score: {iteration.score}/10
                  </span>
                </div>

                <div className="text-sm text-gray-600 mb-2">
                  Task: {iteration.analysis?.task_type?.replace('_', ' ') || 'Unknown'} |
                  Domain: {iteration.analysis?.domain || 'Unknown'}
                </div>

                <div className="text-sm text-gray-700">
                  {iteration.feedback}
                </div>

                {/* Score breakdown */}
                {iteration.score_breakdown && (
                  <div className="mt-3 grid grid-cols-2 gap-2 text-xs">
                    {Object.entries(iteration.score_breakdown).map(([criterion, score]) => (
                      <div key={criterion} className="flex justify-between">
                        <span className="text-gray-600 capitalize">
                          {criterion.replace('_', ' ')}:
                        </span>
                        <span className="font-medium">{score}/10</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Improvement Summary */}
      {improvement > 0 && (
        <div className="mt-6 p-4 bg-green-50 border border-green-200 rounded-lg">
          <div className="flex items-center">
            <TrendingUp className="w-5 h-5 text-green-600 mr-2" />
            <div>
              <h4 className="font-medium text-green-800">Optimization Successful!</h4>
              <p className="text-sm text-green-700">
                Prompt quality improved by {improvement} points over {total_iterations} iterations.
              </p>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

export default OptimizationPanel