#pragma once
#include <string>
#include <vector>

#include <nlohmann/json.hpp>

#include "model.hpp"

std::string model_dir();                       // ENGINE_TEST_MODEL_DIR or ../../model (repo's model/ folder)
std::string read_file(const std::string& path);
std::string make_png(int w, int h, int channels);  // deterministic gradient PNG
const Model& shared_model();                   // loaded once for all tests
const Model& shared_int8_model();              // model/artifacts_int8, loaded once
nlohmann::json reference();                    // model/test_data/reference.json
nlohmann::json reference_int8();               // model/test_data/reference_int8.json
