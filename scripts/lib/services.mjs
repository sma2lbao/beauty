#!/usr/bin/env node
/**
 * services.json 的消费入口:dev/reset/seed/migrate 等脚本共用的单一服务清单。
 *
 * 子命令:
 *   dev     每行 name|port|health(dev.mjs 启动与健康检查)
 *   ports   一行空格分隔的端口(reset-local.mjs 运行中检测)
 *   dbs     每行一个数据库名(reset-local.mjs 建库/删库)
 *   migrate 每行 name|envPrefix|database(有 alembic 的服务)
 *   port <name>  单个服务端口(seed-local.mjs 拼 URL)
 *
 * 也可作为 ESM 模块导入:loadServices()/findService()。
 * 不在本文件里做 git/文件系统探测;清单就是唯一真源。
 */
import { readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..');

export function loadServices() {
  const manifest = JSON.parse(
    readFileSync(join(root, 'scripts', 'services.json'), 'utf8'),
  );
  return manifest.services;
}

export function findService(name) {
  return loadServices().find((service) => service.name === name) ?? null;
}

const isMain =
  process.argv[1] &&
  resolve(process.argv[1]) === fileURLToPath(import.meta.url);

if (isMain) {
  const services = loadServices();
  const [command, ...args] = process.argv.slice(2);

  switch (command) {
    case 'dev':
      for (const service of services) {
        console.log(`${service.name}|${service.port}|${service.health}`);
      }
      break;
    case 'ports':
      console.log(services.map((service) => service.port).join(' '));
      break;
    case 'dbs':
      for (const service of services) {
        if (service.database) console.log(service.database);
      }
      break;
    case 'migrate':
      for (const service of services) {
        if (service.alembic) {
          console.log(
            `${service.name}|${service.envPrefix}|${service.database}`,
          );
        }
      }
      break;
    case 'port': {
      const service = findService(args[0]);
      if (!service) {
        console.error(`unknown service: ${args[0]}`);
        process.exit(1);
      }
      console.log(service.port);
      break;
    }
    default:
      console.error('usage: services.mjs dev|ports|dbs|migrate|port <name>');
      process.exit(2);
  }
}
