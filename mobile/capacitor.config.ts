import type { CapacitorConfig } from '@capacitor/cli';

const config: CapacitorConfig = {
  appId: 'no.falkp.rwr',
  appName: 'RWR',
  webDir: 'www',
  backgroundColor: '#000000',
  android: {
    allowMixedContent: false,
  },
  ios: {
    contentInset: 'never',
    preferredContentMode: 'mobile',
  },
  plugins: {
    StatusBar: {
      overlaysWebView: true,
      style: 'LIGHT',
      backgroundColor: '#000000',
    },
  },
};

export default config;