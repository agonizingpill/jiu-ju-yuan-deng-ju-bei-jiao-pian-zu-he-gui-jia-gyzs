import numpy as np
from scipy.optimize import nnls
from sklearn.decomposition import NMF


def _nmf_model(history):
    model = NMF(n_components=2, init='nndsvda', max_iter=1000, random_state=24)
    model.fit(np.asarray(history, dtype=float))
    return model


def _distinguishable(restricted):
    # 只有一个实测波段时，两个成分在该波段上恒成比例，无法区分
    if restricted.shape[1] < 2:
        return False
    first, second = restricted[0], restricted[1]
    norm_first, norm_second = np.linalg.norm(first), np.linalg.norm(second)
    if norm_first < 1e-12 or norm_second < 1e-12:
        return False
    cosine = float(np.dot(first, second) / (norm_first * norm_second))
    # 两成分在实测波段上的谱形近乎平行时，系数不可辨识，缺项留空
    return abs(cosine) < 0.99


def light_estimate(data):
    observed = {int(band): value for band, value in data['observed'].items()}
    model = _nmf_model(data['history'])
    components = model.components_
    bands = sorted(observed)
    observed_index = [band - 1 for band in bands]
    restricted = components[:, observed_index]
    coefficients = None
    if _distinguishable(restricted):
        coefficients, _ = nnls(restricted.T,
                               np.asarray([observed[band] for band in bands], dtype=float))
        reconstructed = coefficients @ components
        estimates = [None if index + 1 in observed else round(float(reconstructed[index]), 4)
                     for index in range(components.shape[1])]
        reason = '复测全谱两成分 NMF 拟合，仅回填缺测波段'
    else:
        estimates = [None] * components.shape[1]
        reason = '两种成分在实测波段上无法区分，缺项留空'
    return {'estimates': estimates,
            'observed_bands': bands,
            'coefficients': [] if coefficients is None else np.round(coefficients, 4).tolist(),
            'reason': reason,
            'version': data['version'],
            'references': len(data['history'])}


def calculate(data):
    if data.get('kind') == 'light_estimate':
        return light_estimate(data)
    model = _nmf_model(data['history'])
    observation = np.asarray([data['target']['bands']])
    coeff = model.transform(observation)
    approximate = coeff @ model.components_
    return {'coefficients': coeff[0].round(4).tolist(), 'dominant': int(coeff.argmax()) + 1,
            'mean_error': round(float(np.mean(abs(approximate - observation))), 5),
            'references': len(data['history'])}
