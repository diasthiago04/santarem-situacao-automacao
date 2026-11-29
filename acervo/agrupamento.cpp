#include <Rcpp.h>
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <numeric>
#include <unordered_map>
#include <vector>
using namespace Rcpp;

static std::int64_t chave(int x, int y) {
  return static_cast<std::int64_t>(y) * 10000 + x;
}

// [[Rcpp::export]]
List reconstruir_grafo(NumericMatrix xy, NumericVector segundos,
                       NumericVector dias, Function area_minima) {
  const int n = xy.nrow();
  std::vector<int> pai(n), tamanho(n, 1), identidade(n), alias(n + 1);
  std::vector<int> dono(n);
  NumericVector confirmado(n, NA_REAL);
  std::iota(pai.begin(), pai.end(), 0);
  std::vector<std::vector<int>> pendentes(n);
  std::unordered_map<std::int64_t, std::vector<int>> grade;

  const auto raiz = [&](int j) {
    while (pai[j] != j) {
      pai[j] = pai[pai[j]];
      j = pai[j];
    }
    return j;
  };
  const auto juntar = [&](int a, int b) {
    a = raiz(a);
    b = raiz(b);
    if (a == b) return;
    if (tamanho[b] > tamanho[a]) std::swap(a, b);
    pai[b] = a;
    tamanho[a] += tamanho[b];
    pendentes[a].insert(pendentes[a].end(), pendentes[b].begin(), pendentes[b].end());
    std::vector<int>().swap(pendentes[b]);
    if (identidade[a] && identidade[b]) {
      const int anterior = std::min(identidade[a], identidade[b]);
      alias[std::max(identidade[a], identidade[b])] = anterior;
      identidade[a] = anterior;
    } else if (identidade[b]) {
      identidade[a] = identidade[b];
    }
  };

  int contador = 0;
  for (int inicio = 0; inicio < n;) {
    int fim = inicio + 1;
    while (fim < n && segundos[fim] == segundos[inicio]) ++fim;
    for (int j = inicio; j < fim; ++j) {
      pendentes[j].push_back(j);
      const int ix = std::floor(xy(j, 0) / 800), iy = std::floor(xy(j, 1) / 800);
      std::vector<int> vizinhos;
      for (int dx = -1; dx <= 1; ++dx) {
        for (int dy = -1; dy <= 1; ++dy) {
          auto item = grade.find(chave(ix + dx, iy + dy));
          if (item == grade.end()) continue;
          for (auto it = item->second.rbegin(); it != item->second.rend(); ++it) {
            if (segundos[j] - segundos[*it] > 120 * 3600) break;
            const double x = xy(j, 0) - xy(*it, 0), y = xy(j, 1) - xy(*it, 1);
            if (x*x + y*y <= 800.0 * 800.0) vizinhos.push_back(*it);
          }
        }
      }
      std::sort(vizinhos.begin(), vizinhos.end());
      for (int k : vizinhos) juntar(j, k);
      grade[chave(ix, iy)].push_back(j);
    }
    for (int j = inicio; j < fim; ++j) {
      const int r = raiz(j);
      auto &p = pendentes[r];
      if (p.empty()) continue;
      if (!identidade[r] && p.size() >= 3) {
        double xmin = xy(p[0], 0), xmax = xmin, ymin = xy(p[0], 1), ymax = ymin;
        for (int k : p) {
          xmin = std::min(xmin, xy(k,0)); xmax = std::max(xmax, xy(k,0));
          ymin = std::min(ymin, xy(k,1)); ymax = std::max(ymax, xy(k,1));
        }
        if ((xmax - xmin + 800) * (ymax - ymin + 800) >= 1e6) {
          IntegerVector idx(p.size());
          for (std::size_t k = 0; k < p.size(); ++k) idx[k] = p[k] + 1;
          if (as<bool>(area_minima(idx))) {
            identidade[r] = ++contador;
            alias[contador] = contador;
          }
        }
      }
      if (identidade[r]) {
        for (int k : p) { dono[k] = identidade[r]; confirmado[k] = dias[inicio]; }
        std::vector<int>().swap(p);
      }
    }
    inicio = fim;
    if ((inicio & 8191) == 0) checkUserInterrupt();
  }
  for (int &id : dono) {
    while (id && alias[id] != id) id = alias[id];
  }
  return List::create(_["evento"] = dono, _["dia_visivel"] = confirmado);
}
