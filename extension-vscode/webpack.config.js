// webpack.config.js — Production-grade bundler for VS Code extension
// Produces a single, tree-shaken dist/extension.js with no source maps in release.
'use strict';

const path    = require('path');
const webpack = require('webpack');

const isProd = process.env.NODE_ENV === 'production';

/** @type {import('webpack').Configuration} */
const config = {
  name: 'extension',
  target: 'node',
  mode: isProd ? 'production' : 'development',

  entry: './src/extension.ts',

  output: {
    path: path.resolve(__dirname, 'dist'),
    filename: 'extension.js',
    libraryTarget: 'commonjs2',
    // No runtime chunk — keep it a single file for Marketplace
    clean: true,
  },

  // Source maps only in development; omit entirely from VSIX in production
  devtool: isProd ? false : 'nosources-source-map',

  resolve: {
    extensions: ['.ts', '.tsx', '.js'],
    // Exclude browser-specific zustand entry; use the node-compatible one
    mainFields: ['main', 'module'],
  },

  module: {
    rules: [
      {
        test: /\.tsx?$/,
        exclude: /node_modules/,
        use: {
          loader: 'ts-loader',
          options: {
            // Skip type checking in webpack pass — tsc --noEmit is the type gate
            transpileOnly: true,
            compilerOptions: {
              module: 'esnext',
              moduleResolution: 'bundler',
            },
          },
        },
      },
    ],
  },

  externals: {
    // VS Code API must never be bundled
    vscode: 'commonjs vscode',
  },

  optimization: {
    // Full minification + tree shaking in production
    minimize: isProd,
    usedExports: true,
    sideEffects: true,
  },

  plugins: [
    // Inject build-time environment variables into the bundle.
    // Set SENTRY_DSN as a CI secret — never hard-code it here.
    new webpack.DefinePlugin({
      'process.env.SENTRY_DSN': JSON.stringify(process.env.SENTRY_DSN || ''),
      'process.env.NODE_ENV':   JSON.stringify(isProd ? 'production' : 'development'),
      'process.env.UNIVERSAL_AI_ALLOW_TOKEN_SIGNIN': JSON.stringify(process.env.UNIVERSAL_AI_ALLOW_TOKEN_SIGNIN || ''),
    }),
  ],

  performance: {
    // Warn if the bundled extension exceeds 2 MB
    hints: isProd ? 'warning' : false,
    maxAssetSize: 2 * 1024 * 1024,
    maxEntrypointSize: 2 * 1024 * 1024,
  },

  stats: {
    all: false,
    errors: true,
    warnings: true,
    assets: true,
    version: false,
    timings: true,
  },
};

module.exports = config;
