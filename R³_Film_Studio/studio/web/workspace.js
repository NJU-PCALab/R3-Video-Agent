// Drafts are private to the installation, including when its port is reused.
const prefix = document.documentElement.dataset.workspace + "/";
function scopedStorage(name) {
  return {
    getItem(key) { return window[name].getItem(prefix + key); },
    setItem(key, value) { window[name].setItem(prefix + key, value); },
    removeItem(key) { window[name].removeItem(prefix + key); }
  };
}

export const tabDrafts = scopedStorage("sessionStorage");
export const savedDrafts = scopedStorage("localStorage");
