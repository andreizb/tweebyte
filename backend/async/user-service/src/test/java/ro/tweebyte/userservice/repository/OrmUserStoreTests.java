/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.userservice.repository;

import org.hibernate.cfg.Configuration;
import org.junit.jupiter.api.Test;

import ro.tweebyte.userservice.entity.MediaAssetEntity;
import ro.tweebyte.userservice.entity.UserEntity;

class OrmUserStoreTests {

	@Test
	void preservesAccountAndMediaSemanticsThroughTheThreeApisOnBothThreadTypes() throws Exception {
		var config = new Configuration().addAnnotatedClass(UserEntity.class).addAnnotatedClass(MediaAssetEntity.class)
			.setProperty("hibernate.connection.url", "jdbc:h2:mem:account_media")
			.setProperty("hibernate.hbm2ddl.auto", "create-drop");
		UserStoreContract.verify(config);
	}

}
